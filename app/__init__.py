"""DeployEase Flask application factory."""

from __future__ import annotations

import os
from flask import Flask, jsonify, render_template, request
from flask_login import current_user
from flask_wtf.csrf import CSRFError

from config import CONFIG_MAP
from app.extensions import csrf, db, login_manager


def create_app(config_name: str | None = None) -> Flask:
    env = config_name or os.getenv("FLASK_ENV", "development")
    cfg_class = CONFIG_MAP.get(env, CONFIG_MAP["development"])

    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config.from_object(cfg_class)

    # Extensions
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    from app.models import Notification, User

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    # Register blueprints
    from app.routes.auth import auth_bp
    from app.routes.main import main_bp
    from app.routes.api import api_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp)

    # Security response headers
    @app.after_request
    def apply_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        return response

    # Context globals available in every template
    @app.context_processor
    def inject_globals():
        unread_count = 0
        aws_is_mock = bool(app.config.get("AWS_MOCK_MODE", True))
        if current_user.is_authenticated:
            try:
                unread_count = Notification.query.filter_by(
                    user_id=current_user.id, is_read=False
                ).count()
                from app.aws.provider import get_aws_adapter

                aws_is_mock = get_aws_adapter().is_mock
            except Exception:
                pass
        return {
            "unread_notifications_count": unread_count,
            "aws_is_mock_global": aws_is_mock,
            "platform_name": "DeployEase",
        }

    # Error handlers
    @app.errorhandler(CSRFError)
    def handle_csrf_error(exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": f"CSRF validation failed: {exc.description}"}), 400
        return render_template("errors/error.html", code=400, title="Security Validation Failed", message="Your session token expired. Please refresh the page and try again."), 400

    @app.errorhandler(403)
    def forbidden(_):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Access Denied."}), 403
        return render_template("errors/error.html", code=403, title="Access Denied", message="You do not have permission to view this resource."), 403

    @app.errorhandler(404)
    def not_found(_):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found."}), 404
        return render_template("errors/error.html", code=404, title="Page Not Found", message="The requested page could not be found."), 404

    @app.errorhandler(500)
    def server_error(_):
        db.session.rollback()
        if request.path.startswith("/api/"):
            return jsonify({"error": "An internal server error occurred."}), 500
        return render_template("errors/error.html", code=500, title="Server Error", message="Something went wrong. Please check server logs and try again."), 500

    # Initialize schema & predefined templates
    with app.app_context():
        if app.config.get("TESTING") or app.config.get("AUTO_SEED_TEMPLATES"):
            try:
                db.create_all()
                from app.services.seed_service import (
                    ensure_default_admin_from_env,
                    seed_templates_and_settings,
                )

                seed_templates_and_settings()
                ensure_default_admin_from_env()
            except Exception as exc:
                # Don't crash import if MySQL isn't started yet; run/init script surfaces clearly
                app.logger.warning(f"Database initialization skipped during startup: {exc}")

    # Background health monitoring & scheduled server worker
    if app.config.get("ENABLE_BACKGROUND_WORKERS") and not app.config.get("TESTING"):
        if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            from app.services.monitor_service import start_health_monitor_thread
            from app.services.scheduler_service import start_scheduler_thread

            start_health_monitor_thread(app)
            start_scheduler_thread(app)

    return app
