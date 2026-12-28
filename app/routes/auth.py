"""Authentication, registration, password reset, and landing routes (SRS Module 1)."""

from __future__ import annotations

from datetime import timedelta
import hashlib
import secrets

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import db
from app.models import Application, Deployment, User, utcnow
from app.services.audit import log_activity
from app.utils.security import is_safe_redirect_target, validate_password_strength

auth_bp = Blueprint("auth", __name__)


def _hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@auth_bp.route("/")
def landing():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    stats = {
        "apps": Application.query.count(),
        "deployments": Deployment.query.count(),
        "users": User.query.count(),
    }
    return render_template("landing.html", stats=stats)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if len(name) < 2:
            flash("Please enter your full name (at least 2 characters).", "danger")
            return render_template("auth/register.html", name=name, email=email), 400
        if "@" not in email or "." not in email.split("@")[-1]:
            flash("Please enter a valid email address.", "danger")
            return render_template("auth/register.html", name=name, email=email), 400
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/register.html", name=name, email=email), 400

        pw_ok, pw_msg = validate_password_strength(password)
        if not pw_ok:
            flash(pw_msg, "danger")
            return render_template("auth/register.html", name=name, email=email), 400

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
            return render_template("auth/register.html", name=name, email=email), 409

        # First registered account automatically receives Administrator role
        is_first_user = User.query.count() == 0
        user = User(
            name=name,
            email=email,
            role="admin" if is_first_user else "developer",
            is_active=True,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        log_activity(
            activity=f"User registered: {email} (role: {user.role})",
            activity_type="user_register",
            user_id=user.id,
            status="SUCCESS",
        )

        if is_first_user:
            flash(
                "Registration successful! As the first user, your account has Administrator privileges. Please sign in.",
                "success",
            )
        else:
            flash("Registration successful! Please sign in with your credentials.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        remember = bool(request.form.get("remember"))

        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(password):
            log_activity(
                activity=f"Failed login attempt for {email or 'unknown'}",
                activity_type="login_failed",
                user_id=user.id if user else None,
                status="FAILED",
            )
            flash("Invalid email or password.", "danger")
            return render_template("auth/login.html", email=email), 401

        if not user.is_active:
            flash("Your account has been disabled. Contact an Administrator.", "danger")
            return render_template("auth/login.html", email=email), 403

        login_user(user, remember=remember)
        session.permanent = True
        user.last_login_at = utcnow()
        db.session.commit()

        log_activity(
            activity=f"User logged in ({user.email})",
            activity_type="login",
            user_id=user.id,
            status="SUCCESS",
        )

        next_page = request.args.get("next")
        if is_safe_redirect_target(next_page):
            return redirect(next_page)
        return redirect(url_for("main.dashboard"))

    return render_template("auth/login.html")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    uid = current_user.id
    email = current_user.email
    logout_user()
    session.clear()
    log_activity(
        activity=f"User logged out ({email})",
        activity_type="logout",
        user_id=uid,
        status="SUCCESS",
    )
    flash("You have been logged out securely.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    reset_url_preview = None
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        user = User.query.filter_by(email=email).first()
        if user:
            raw_token = secrets.token_urlsafe(32)
            user.reset_token_hash = _hash_reset_token(raw_token)
            user.reset_token_expires_at = utcnow() + timedelta(minutes=30)
            db.session.commit()
            log_activity(
                activity=f"Password reset token generated for {user.email}",
                activity_type="password_reset_request",
                user_id=user.id,
                status="INFO",
            )
            # Only display direct reset link in local dev/testing/mock environments without SMTP
            if current_app.config.get("DEBUG") or current_app.config.get("TESTING") or current_app.config.get("AWS_MOCK_MODE"):
                reset_url_preview = url_for("auth.reset_password", token=raw_token, _external=False)
        flash(
            "If an account exists for that email, a password reset link has been generated (valid for 30 minutes).",
            "info",
        )
    return render_template("auth/forgot_password.html", reset_url_preview=reset_url_preview)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    token_hash = _hash_reset_token(token)
    user = User.query.filter_by(reset_token_hash=token_hash).first()
    if not user or not user.reset_token_expires_at or user.reset_token_expires_at < utcnow():
        flash("Invalid or expired password reset link. Please request a new one.", "danger")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/reset_password.html", token=token), 400
        pw_ok, pw_msg = validate_password_strength(password)
        if not pw_ok:
            flash(pw_msg, "danger")
            return render_template("auth/reset_password.html", token=token), 400

        user.set_password(password)
        user.reset_token_hash = None
        user.reset_token_expires_at = None
        db.session.commit()

        log_activity(
            activity=f"Password reset completed for {user.email}",
            activity_type="password_reset_complete",
            user_id=user.id,
            status="SUCCESS",
        )
        flash("Password reset confirmation: your password has been updated. Please sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/reset_password.html", token=token)


@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_profile":
            new_name = (request.form.get("name") or "").strip()
            if len(new_name) < 2:
                flash("Name must be at least 2 characters.", "danger")
            else:
                current_user.name = new_name
                db.session.commit()
                log_activity("Updated user profile name", "profile_update", user_id=current_user.id)
                flash("Profile updated successfully.", "success")
        elif action == "change_password":
            old_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            confirm_pw = request.form.get("confirm_password") or ""
            if not current_user.check_password(old_pw):
                flash("Current password is incorrect.", "danger")
            elif new_pw != confirm_pw:
                flash("New passwords do not match.", "danger")
            else:
                ok, msg = validate_password_strength(new_pw)
                if not ok:
                    flash(msg, "danger")
                else:
                    current_user.set_password(new_pw)
                    db.session.commit()
                    log_activity("Changed account password", "password_change", user_id=current_user.id)
                    flash("Password changed successfully.", "success")
        return redirect(url_for("auth.profile"))

    return render_template("auth/profile.html")
