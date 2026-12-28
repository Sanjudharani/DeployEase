"""Authorization decorators and access helpers."""

from __future__ import annotations

from functools import wraps
from flask import abort, jsonify, redirect, request, url_for, flash
from flask_login import current_user


def admin_required(view):
    """Restrict access to Administrator role only."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("auth.login", next=request.path))
        if not current_user.is_admin:
            if request.path.startswith("/api/"):
                return (
                    jsonify({"error": "Access Denied. Administrator privileges required."}),
                    403,
                )
            flash("Access Denied. Administrator privileges are required for this page.", "danger")
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def can_access_application(user, app_obj) -> bool:
    """Admins can access all applications; developers can access their own."""
    if not user or not user.is_authenticated:
        return False
    if user.is_admin:
        return True
    return app_obj.created_by == user.id


def can_manage_deployment(user, deployment_obj) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_admin:
        return True
    return deployment_obj.application.created_by == user.id or deployment_obj.deployed_by == user.id
