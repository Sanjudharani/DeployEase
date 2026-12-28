"""Dashboard and authenticated page routes for all DeployEase modules."""

from __future__ import annotations

from flask import Blueprint, abort, current_app, render_template, request
from flask_login import current_user, login_required

from app.aws.provider import get_aws_adapter, get_aws_catalog
from app.models import (
    Application,
    Deployment,
    DeploymentTemplate,
    PlatformSetting,
)
from app.utils.decorators import admin_required, can_access_application, can_manage_deployment
from app.utils.pricing import APP_TYPES, DEFAULT_PORTS

main_bp = Blueprint("main", __name__)


def _scoped_applications_query():
    if current_user.is_admin:
        return Application.query
    return Application.query.filter_by(created_by=current_user.id)


@main_bp.route("/dashboard")
@login_required
def dashboard():
    adapter = get_aws_adapter()
    return render_template(
        "dashboard/index.html",
        aws_is_mock=adapter.is_mock,
    )


@main_bp.route("/applications")
@login_required
def applications_list():
    templates = DeploymentTemplate.query.order_by(DeploymentTemplate.application_type.asc()).all()
    return render_template(
        "applications/list.html",
        app_types=APP_TYPES,
        default_ports=DEFAULT_PORTS,
        templates=[t.to_dict() for t in templates],
    )


@main_bp.route("/applications/<int:app_id>")
@login_required
def application_detail(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        abort(403)
    templates = DeploymentTemplate.query.filter_by(status="active").order_by(DeploymentTemplate.template_name.asc()).all()
    catalog = get_aws_catalog()
    ssh_cidr = PlatformSetting.get_value(
        "allowed_ssh_cidr", current_app.config.get("ALLOWED_SSH_CIDR", "203.0.113.10/32")
    )
    return render_template(
        "applications/detail.html",
        app=app_obj,
        app_types=APP_TYPES,
        templates=templates,
        catalog=catalog,
        default_ssh_cidr=ssh_cidr,
        default_region=PlatformSetting.get_value(
            "aws_default_region", current_app.config.get("AWS_DEFAULT_REGION", "us-east-1")
        ),
    )


@main_bp.route("/templates")
@login_required
def templates_page():
    return render_template("templates_mgmt/index.html", app_types=APP_TYPES, default_ports=DEFAULT_PORTS)


@main_bp.route("/deployments")
@login_required
def deployments_list():
    apps = _scoped_applications_query().order_by(Application.app_name.asc()).all()
    return render_template("deployments/list.html", apps=apps)


@main_bp.route("/deployments/new")
@login_required
def new_deployment():
    apps = _scoped_applications_query().order_by(Application.app_name.asc()).all()
    templates = DeploymentTemplate.query.filter_by(status="active").order_by(DeploymentTemplate.application_type.asc()).all()
    preselect_app_id = request.args.get("app_id", type=int)
    catalog = get_aws_catalog()
    ssh_cidr = PlatformSetting.get_value(
        "allowed_ssh_cidr", current_app.config.get("ALLOWED_SSH_CIDR", "203.0.113.10/32")
    )
    default_region = PlatformSetting.get_value(
        "aws_default_region", current_app.config.get("AWS_DEFAULT_REGION", "us-east-1")
    )
    return render_template(
        "deployments/new.html",
        apps=apps,
        templates=templates,
        preselect_app_id=preselect_app_id,
        catalog=catalog,
        default_ssh_cidr=ssh_cidr,
        default_region=default_region,
    )


@main_bp.route("/deployments/<int:deployment_id>")
@login_required
def deployment_detail(deployment_id: int):
    dep = Deployment.query.get_or_404(deployment_id)
    if not can_manage_deployment(current_user, dep):
        abort(403)
    return render_template("deployments/detail.html", deployment=dep)


@main_bp.route("/deployments/compare")
@login_required
def deployments_compare():
    apps = _scoped_applications_query().order_by(Application.app_name.asc()).all()
    return render_template("deployments/compare.html", apps=apps)


@main_bp.route("/monitoring")
@login_required
def monitoring_page():
    interval = PlatformSetting.get_value(
        "health_check_interval_seconds",
        str(current_app.config.get("HEALTH_CHECK_INTERVAL_SECONDS", 45)),
    )
    return render_template("monitoring/index.html", refresh_interval=int(interval))


@main_bp.route("/servers")
@login_required
def servers_page():
    return render_template("servers/index.html")


@main_bp.route("/costs")
@login_required
def costs_page():
    return render_template("costs/index.html")


@main_bp.route("/schedules")
@login_required
def schedules_page():
    apps = _scoped_applications_query().order_by(Application.app_name.asc()).all()
    return render_template("schedules/index.html", apps=apps)


@main_bp.route("/resources")
@login_required
def resources_page():
    apps = _scoped_applications_query().order_by(Application.app_name.asc()).all()
    return render_template("resources/index.html", apps=apps)


@main_bp.route("/notifications")
@login_required
def notifications_page():
    return render_template("notifications/index.html")


@main_bp.route("/admin/users")
@login_required
@admin_required
def admin_users():
    return render_template("admin/users.html")


@main_bp.route("/admin/aws")
@login_required
@admin_required
def admin_aws():
    catalog = get_aws_catalog()
    return render_template("admin/aws.html", catalog=catalog)


@main_bp.route("/admin/activity")
@login_required
@admin_required
def admin_activity():
    return render_template("admin/activity.html")
