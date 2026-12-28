"""Seed predefined SRS deployment templates and default platform settings.

NOTE: We NEVER seed fake dashboard statistics in production/normal runs.
Predefined deployment templates (PHP, Laravel, Python Flask, Node.js, WordPress)
are core reference definitions specified in SRS Module 5.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import current_app

from app.extensions import db
from app.models import DeploymentTemplate, PlatformSetting, User


PREDEFINED_TEMPLATES = [
    {
        "template_name": "PHP Standard (Apache)",
        "application_type": "PHP",
        "version": "1.0.0",
        "default_port": 80,
        "script_file": "php_deploy.sh",
        "description": (
            "Installs Apache2, PHP with required extensions (mysql, curl, gd, mbstring, xml, zip), "
            "MySQL client, Git, clones repository, configures permissions and Apache VirtualHost."
        ),
        "required_files": ["index.php"],
        "packages": ["Apache2", "PHP", "php-mysql", "php-mbstring", "mysql-client", "Git"],
    },
    {
        "template_name": "Laravel Production (Apache + Composer)",
        "application_type": "Laravel",
        "version": "1.0.0",
        "default_port": 80,
        "script_file": "laravel_deploy.sh",
        "description": (
            "Installs PHP + extensions, Composer, Git, runs composer install, configures .env and "
            "storage permissions, caches config/routes, and serves /public via Apache."
        ),
        "required_files": ["artisan", "composer.json"],
        "packages": ["Apache2", "PHP", "Composer", "php-bcmath", "php-intl", "Git"],
    },
    {
        "template_name": "Python Flask (Gunicorn + Nginx)",
        "application_type": "Python Flask",
        "version": "1.0.0",
        "default_port": 5000,
        "script_file": "flask_deploy.sh",
        "description": (
            "Installs Python3, pip, virtual environment, requirements.txt, Gunicorn WSGI server, "
            "systemd daemon service, and Nginx reverse proxy."
        ),
        "required_files": ["app.py", "requirements.txt"],
        "packages": ["Python 3", "pip", "venv", "Gunicorn", "Nginx", "systemd"],
    },
    {
        "template_name": "Node.js App (PM2 + Nginx)",
        "application_type": "Node.js",
        "version": "1.0.0",
        "default_port": 3000,
        "script_file": "nodejs_deploy.sh",
        "description": (
            "Installs Node.js 20 LTS, npm, Git, production dependencies, PM2 process manager "
            "with startup persistence, and Nginx reverse proxy."
        ),
        "required_files": ["package.json"],
        "packages": ["Node.js 20 LTS", "NPM", "PM2", "Nginx", "Git"],
    },
    {
        "template_name": "WordPress CMS (Apache + PHP)",
        "application_type": "WordPress",
        "version": "1.0.0",
        "default_port": 80,
        "script_file": "wordpress_deploy.sh",
        "description": (
            "Installs Apache2, PHP extensions, downloads WordPress, configures wp-config.php "
            "from application database environment variables, sets secure permissions and VirtualHost."
        ),
        "required_files": ["wp-config-sample.php", "index.php"],
        "packages": ["Apache2", "PHP", "WordPress Latest", "php-soap", "php-intl", "mysql-client"],
    },
]


def seed_templates_and_settings() -> None:
    """Idempotently create the 5 predefined SRS deployment templates and baseline settings."""
    script_dir: Path = current_app.config["TEMPLATES_SCRIPT_DIR"]

    for item in PREDEFINED_TEMPLATES:
        existing = DeploymentTemplate.query.filter_by(template_name=item["template_name"]).first()
        if existing:
            continue
        script_path = script_dir / item["script_file"]
        script_content = script_path.read_text(encoding="utf-8") if script_path.exists() else ""
        tpl = DeploymentTemplate(
            template_name=item["template_name"],
            application_type=item["application_type"],
            description=item["description"],
            script_path=f"scripts/templates/{item['script_file']}",
            script_content=script_content,
            version=item["version"],
            status="active",
            is_system=True,
            default_port=item["default_port"],
            required_files_json=json.dumps(item["required_files"]),
            packages_json=json.dumps(item["packages"]),
        )
        db.session.add(tpl)

    defaults = [
        ("aws_mock_mode", "true" if current_app.config.get("AWS_MOCK_MODE", True) else "false", "Use simulated AWS adapter instead of live Boto3"),
        ("aws_default_region", current_app.config.get("AWS_DEFAULT_REGION", "us-east-1"), "Default AWS region for new deployments"),
        ("allowed_ssh_cidr", current_app.config.get("ALLOWED_SSH_CIDR", "203.0.113.10/32"), "Authorized CIDR block for SSH port 22"),
        ("health_check_interval_seconds", str(current_app.config.get("HEALTH_CHECK_INTERVAL_SECONDS", 45)), "Periodic HTTP health check interval (30-300s)"),
        ("monthly_budget_usd", str(current_app.config.get("MONTHLY_BUDGET_USD", 100.0)), "Monthly estimated AWS budget alert threshold"),
        ("long_running_hours_threshold", str(current_app.config.get("LONG_RUNNING_HOURS_THRESHOLD", 168)), "Hours before flagging a long-running instance"),
    ]
    for key, val, desc in defaults:
        if not db.session.get(PlatformSetting, key):
            db.session.add(PlatformSetting(setting_key=key, setting_value=val, description=desc))

    db.session.commit()


def ensure_default_admin_from_env() -> User | None:
    """Create initial admin account only if explicitly provided via environment variables."""
    import os

    email = os.getenv("DEPLOYEASE_ADMIN_EMAIL", "").strip().lower()
    password = os.getenv("DEPLOYEASE_ADMIN_PASSWORD", "")
    name = os.getenv("DEPLOYEASE_ADMIN_NAME", "Platform Administrator").strip()
    if not email or not password:
        return None
    existing = User.query.filter_by(email=email).first()
    if existing:
        return existing
    admin = User(name=name, email=email, role="admin", is_active=True)
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    return admin
