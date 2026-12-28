"""REST API endpoints for every DeployEase SRS module."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time as dt_time, timedelta
import json

from flask import Blueprint, Response, current_app, jsonify, request
from flask_login import current_user, login_required

from app.aws.provider import get_aws_adapter, get_aws_catalog
from app.deployment.engine import initiate_rollback, start_deployment
from app.extensions import db
from app.models import (
    ActivityLog,
    Application,
    Deployment,
    DeploymentLog,
    DeploymentTemplate,
    EnvironmentConfiguration,
    HealthMonitoring,
    Notification,
    PlatformSetting,
    ResourceTracking,
    RollbackRecord,
    ScheduledTask,
    User,
    utcnow,
)
from app.services.audit import log_activity, notify_user
from app.services.github_service import GitHubService
from app.services.monitor_service import check_application_health
from app.services.validation_service import run_pre_deployment_validation
from app.utils.decorators import admin_required, can_access_application, can_manage_deployment
from app.utils.pricing import APP_TYPES, DEFAULT_PORTS, estimate_instance_cost
from app.utils.security import (
    decrypt_value,
    encrypt_value,
    is_probably_sensitive_key,
    mask_value,
    validate_branch_name,
    validate_env_var_name,
    validate_github_url,
    validate_port,
    validate_ssh_cidr,
)

api_bp = Blueprint("api", __name__, url_prefix="/api")


def _json_error(message: str, status: int = 400, **extra):
    payload = {"error": message}
    payload.update(extra)
    return jsonify(payload), status


def _scoped_apps_query():
    if current_user.is_admin:
        return Application.query
    return Application.query.filter_by(created_by=current_user.id)


def _scoped_deployments_query():
    if current_user.is_admin:
        return Deployment.query
    return Deployment.query.join(Application, Deployment.application_id == Application.id).filter(
        Application.created_by == current_user.id
    )


def _scoped_resources_query():
    if current_user.is_admin:
        return ResourceTracking.query
    return ResourceTracking.query.filter_by(owner_id=current_user.id)


def _parse_date_range(args) -> tuple[datetime, datetime, str]:
    range_key = (args.get("range") or "30d").lower()
    now = utcnow()
    if range_key == "today":
        start = datetime.combine(now.date(), dt_time.min)
        end = now
    elif range_key == "7d":
        start = now - timedelta(days=7)
        end = now
    elif range_key == "custom":
        start_s = args.get("start")
        end_s = args.get("end")
        try:
            start = datetime.strptime(start_s, "%Y-%m-%d") if start_s else now - timedelta(days=30)
            end = (
                datetime.combine(datetime.strptime(end_s, "%Y-%m-%d").date(), dt_time.max)
                if end_s
                else now
            )
        except ValueError:
            start = now - timedelta(days=30)
            end = now
            range_key = "30d"
    else:
        range_key = "30d"
        start = now - timedelta(days=30)
        end = now
    return start, end, range_key


# =============================================================================
# Dashboard & Analytics (SRS Module 2)
# =============================================================================
@api_bp.route("/dashboard/summary")
@login_required
def dashboard_summary():
    start_dt, end_dt, range_key = _parse_date_range(request.args)

    apps = _scoped_apps_query().all()
    all_deps = _scoped_deployments_query().all()
    filtered_deps = [d for d in all_deps if d.deployed_at and start_dt <= d.deployed_at <= end_dt]

    total_apps = len(apps)
    total_deployments = len(filtered_deps)
    successful_deployments = sum(1 for d in filtered_deps if d.deployment_status in ("Running", "Rolled Back"))
    failed_deployments = sum(1 for d in filtered_deps if d.deployment_status == "Failed")
    active_deployments = sum(
        1
        for d in all_deps
        if d.deployment_status in ("Pending", "Validating", "Provisioning", "Installing", "Deploying", "Health Checking", "Rolling Back")
    )
    completed = successful_deployments + failed_deployments
    success_rate = round((successful_deployments / completed) * 100, 1) if completed > 0 else 0.0

    resources = _scoped_resources_query().all()
    ec2_instances = [r for r in resources if r.resource_type == "EC2 Instance" and r.resource_status != "terminated"]
    running_ec2 = sum(1 for r in ec2_instances if r.resource_status == "running")
    stopped_ec2 = sum(1 for r in ec2_instances if r.resource_status == "stopped")
    security_groups = [r for r in resources if r.resource_type == "Security Group" and r.resource_status != "deleted"]

    # Cost calculation from actual tracked EC2 instances
    now = utcnow()
    total_est_cost = 0.0
    cost_by_app: dict[str, float] = defaultdict(float)
    monthly_projected = 0.0
    for r in ec2_instances:
        if r.resource_status == "running":
            hrs = max(0.0, (now - r.created_at).total_seconds() / 3600.0)
            est = estimate_instance_cost(r.instance_type or "t3.micro", r.region, hrs)
            total_est_cost += est["estimated_total"]
            monthly_projected += est["monthly_estimate"]
            label = r.application.app_name if r.application else r.resource_id
            cost_by_app[label] += est["monthly_estimate"]

    # Deployment activity timeline (grouped by day)
    activity_map: dict[str, dict[str, int]] = defaultdict(lambda: {"success": 0, "failed": 0, "other": 0})
    for d in filtered_deps:
        day_key = d.deployed_at.strftime("%Y-%m-%d")
        if d.deployment_status in ("Running", "Rolled Back"):
            activity_map[day_key]["success"] += 1
        elif d.deployment_status == "Failed":
            activity_map[day_key]["failed"] += 1
        else:
            activity_map[day_key]["other"] += 1

    timeline_labels = sorted(activity_map.keys())
    if not timeline_labels:
        timeline_labels = [now.strftime("%Y-%m-%d")]

    # Application distribution by type
    type_counts = Counter(a.deployment_type for a in apps)

    # Health overview
    health_counts = Counter()
    app_health_rows = []
    for a in apps[:8]:
        hc = a.latest_health
        st = hc.health_status if hc else "Unknown"
        health_counts[st] += 1
        app_health_rows.append(
            {
                "id": a.id,
                "app_name": a.app_name,
                "deployment_type": a.deployment_type,
                "status": a.status,
                "health_status": st,
                "response_time": round(hc.response_time, 1) if hc and hc.response_time is not None else None,
                "checked_at": hc.checked_at.isoformat() if hc and hc.checked_at else None,
            }
        )

    recent_deps = [d.to_dict() for d in _scoped_deployments_query().order_by(Deployment.deployed_at.desc()).limit(6).all()]
    if current_user.is_admin:
        recent_activities = [a.to_dict() for a in ActivityLog.query.order_by(ActivityLog.created_at.desc()).limit(8).all()]
    else:
        recent_activities = [
            a.to_dict()
            for a in ActivityLog.query.filter_by(user_id=current_user.id).order_by(ActivityLog.created_at.desc()).limit(8).all()
        ]
    notifications = [
        n.to_dict()
        for n in Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(5).all()
    ]

    adapter = get_aws_adapter()
    budget = float(
        PlatformSetting.get_value("monthly_budget_usd", str(current_app.config.get("MONTHLY_BUDGET_USD", 100.0)))
    )

    return jsonify(
        {
            "range": range_key,
            "aws_is_mock": adapter.is_mock,
            "kpis": {
                "total_applications": total_apps,
                "total_deployments": total_deployments,
                "successful_deployments": successful_deployments,
                "failed_deployments": failed_deployments,
                "active_deployments": active_deployments,
                "running_ec2": running_ec2,
                "stopped_ec2": stopped_ec2,
                "security_groups": len(security_groups),
                "estimated_cost_usd": round(total_est_cost, 2),
                "projected_monthly_usd": round(monthly_projected, 2),
                "monthly_budget_usd": budget,
                "success_rate": success_rate,
            },
            "charts": {
                "activity": {
                    "labels": timeline_labels,
                    "success": [activity_map[k]["success"] for k in timeline_labels],
                    "failed": [activity_map[k]["failed"] for k in timeline_labels],
                },
                "status_breakdown": {
                    "labels": ["Successful", "Failed", "In Progress"],
                    "values": [successful_deployments, failed_deployments, active_deployments],
                },
                "app_distribution": {
                    "labels": list(type_counts.keys()) or ["No Apps"],
                    "values": list(type_counts.values()) or [0],
                },
                "resource_usage": {
                    "labels": ["Running EC2", "Stopped EC2", "Security Groups"],
                    "values": [running_ec2, stopped_ec2, len(security_groups)],
                },
                "cost_estimation": {
                    "labels": list(cost_by_app.keys()) or ["No Running Instances"],
                    "values": [round(v, 2) for v in cost_by_app.values()] or [0],
                },
            },
            "recent_deployments": recent_deps,
            "recent_activities": recent_activities,
            "app_health": app_health_rows,
            "health_summary": dict(health_counts),
            "notifications": notifications,
        }
    )


# =============================================================================
# AWS Reference Catalog & Connection Test
# =============================================================================
@api_bp.route("/aws/catalog")
@login_required
def aws_catalog():
    return jsonify(get_aws_catalog())


@api_bp.route("/aws/test-connection", methods=["POST"])
@login_required
def aws_test_connection():
    data = request.get_json(silent=True) or {}
    region = data.get("region") or PlatformSetting.get_value(
        "aws_default_region", current_app.config.get("AWS_DEFAULT_REGION", "us-east-1")
    )
    adapter = get_aws_adapter()
    conn = adapter.test_connection(region)
    iam = adapter.check_iam_permissions(region) if conn.get("connected") else {"ok": False, "permissions": {}}
    return jsonify({"connection": conn, "iam": iam})


# =============================================================================
# Applications CRUD (SRS Module 3)
# =============================================================================
@api_bp.route("/applications", methods=["GET"])
@login_required
def list_applications():
    q = _scoped_apps_query()
    search = (request.args.get("search") or "").strip()
    app_type = (request.args.get("type") or "").strip()
    status = (request.args.get("status") or "").strip()

    if search:
        like = f"%{search}%"
        q = q.filter(db.or_(Application.app_name.ilike(like), Application.repository_url.ilike(like), Application.description.ilike(like)))
    if app_type:
        q = q.filter_by(deployment_type=app_type)
    if status:
        q = q.filter_by(status=status)

    apps = q.order_by(Application.created_at.desc()).all()
    return jsonify({"applications": [a.to_dict() for a in apps]})


@api_bp.route("/applications", methods=["POST"])
@login_required
def create_application():
    data = request.get_json(silent=True) or {}
    app_name = (data.get("app_name") or "").strip()
    description = (data.get("description") or "").strip()
    repo_url = (data.get("repository_url") or "").strip()
    branch_name = (data.get("branch_name") or "main").strip()
    deployment_type = (data.get("deployment_type") or "").strip()
    template_id = data.get("template_id")
    environment = (data.get("environment") or "development").strip().lower()
    health_check_path = (data.get("health_check_path") or "/").strip() or "/"
    github_token = (data.get("github_token") or "").strip()

    if len(app_name) < 2:
        return _json_error("Application name must be at least 2 characters.")
    if deployment_type not in APP_TYPES:
        return _json_error(f"Unsupported application type. Choose from: {', '.join(APP_TYPES)}.")
    if environment not in ("development", "staging", "production"):
        environment = "development"
    if not health_check_path.startswith("/"):
        health_check_path = "/" + health_check_path

    url_ok, url_msg, _, _ = validate_github_url(repo_url)
    if not url_ok:
        return _json_error(url_msg)

    br_ok, br_msg = validate_branch_name(branch_name)
    if not br_ok:
        return _json_error(br_msg)

    default_port = DEFAULT_PORTS.get(deployment_type, 80)
    port_ok, port_num, port_msg = validate_port(data.get("application_port"), default=default_port)
    if not port_ok:
        return _json_error(port_msg)

    resolved_template_id = None
    if template_id:
        tpl = db.session.get(DeploymentTemplate, int(template_id))
        if not tpl:
            return _json_error("Selected deployment template not found.")
        resolved_template_id = tpl.id
    else:
        tpl = DeploymentTemplate.query.filter_by(application_type=deployment_type, status="active").first()
        if tpl:
            resolved_template_id = tpl.id

    app_obj = Application(
        app_name=app_name,
        description=description,
        repository_url=repo_url,
        branch_name=branch_name,
        deployment_type=deployment_type,
        template_id=resolved_template_id,
        application_port=port_num,
        status="Registered",
        service_status="Stopped",
        environment=environment,
        health_check_path=health_check_path,
        github_token_encrypted=encrypt_value(github_token) if github_token else None,
        created_by=current_user.id,
    )
    db.session.add(app_obj)
    db.session.commit()

    log_activity(
        activity=f"Registered application '{app_obj.app_name}' ({deployment_type})",
        activity_type="app_created",
        application_id=app_obj.id,
    )
    return jsonify({"application": app_obj.to_dict(), "message": "Application registered successfully."}), 201


@api_bp.route("/applications/<int:app_id>", methods=["GET"])
@login_required
def get_application(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    deployments = [d.to_dict() for d in app_obj.deployments.order_by(Deployment.deployed_at.desc()).limit(20).all()]
    health_history = [h.to_dict() for h in app_obj.health_checks.order_by(HealthMonitoring.checked_at.desc()).limit(20).all()]
    resources = [r.to_dict() for r in app_obj.resources.order_by(ResourceTracking.created_at.desc()).all()]
    rollbacks = [rb.to_dict() for rb in app_obj.rollback_records.order_by(RollbackRecord.created_at.desc()).all()]
    return jsonify(
        {
            "application": app_obj.to_dict(),
            "deployments": deployments,
            "health_history": health_history,
            "resources": resources,
            "rollbacks": rollbacks,
        }
    )


@api_bp.route("/applications/<int:app_id>", methods=["PUT"])
@login_required
def update_application(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)

    data = request.get_json(silent=True) or {}
    repo_changed = False

    if "app_name" in data:
        name = (data.get("app_name") or "").strip()
        if len(name) < 2:
            return _json_error("Application name must be at least 2 characters.")
        app_obj.app_name = name
    if "description" in data:
        app_obj.description = (data.get("description") or "").strip()
    if "repository_url" in data:
        url = (data.get("repository_url") or "").strip()
        ok, msg, _, _ = validate_github_url(url)
        if not ok:
            return _json_error(msg)
        if url != app_obj.repository_url:
            repo_changed = True
        app_obj.repository_url = url
    if "branch_name" in data:
        br = (data.get("branch_name") or "").strip()
        ok, msg = validate_branch_name(br)
        if not ok:
            return _json_error(msg)
        app_obj.branch_name = br
    if "deployment_type" in data and data["deployment_type"] in APP_TYPES:
        app_obj.deployment_type = data["deployment_type"]
    if "template_id" in data and data["template_id"]:
        tpl = db.session.get(DeploymentTemplate, int(data["template_id"]))
        if not tpl:
            return _json_error("Template not found.")
        app_obj.template_id = tpl.id
    if "application_port" in data:
        ok, pnum, msg = validate_port(data["application_port"], default=app_obj.application_port)
        if not ok:
            return _json_error(msg)
        app_obj.application_port = pnum
    if "environment" in data and data["environment"] in ("development", "staging", "production"):
        app_obj.environment = data["environment"]
    if "health_check_path" in data:
        hp = (data["health_check_path"] or "/").strip()
        app_obj.health_check_path = hp if hp.startswith("/") else "/" + hp
    if data.get("clear_github_token"):
        app_obj.github_token_encrypted = None
    elif (data.get("github_token") or "").strip():
        app_obj.github_token_encrypted = encrypt_value(data["github_token"].strip())
        repo_changed = True

    db.session.commit()
    log_activity(
        activity=f"Updated application '{app_obj.app_name}'" + (" (repository/token updated)" if repo_changed else ""),
        activity_type="repo_changed" if repo_changed else "app_updated",
        application_id=app_obj.id,
    )
    return jsonify({"application": app_obj.to_dict(), "message": "Application updated successfully."})


@api_bp.route("/applications/<int:app_id>", methods=["DELETE"])
@login_required
def delete_application(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    active_resources = app_obj.resources.filter(ResourceTracking.resource_status.in_(["running", "stopped", "active"])).count()
    if active_resources > 0:
        return _json_error(
            "This application has active AWS resources. Use Environment Destruction to terminate resources safely first.",
            409,
        )
    app_name = app_obj.app_name
    db.session.delete(app_obj)
    db.session.commit()
    log_activity(activity=f"Deleted application record '{app_name}'", activity_type="app_deleted")
    return jsonify({"message": f"Application '{app_name}' deleted."})


# =============================================================================
# GitHub Integration (SRS Module 4)
# =============================================================================
@api_bp.route("/github/inspect", methods=["POST"])
@login_required
def github_inspect():
    data = request.get_json(silent=True) or {}
    repo_url = (data.get("repository_url") or "").strip()
    branch = (data.get("branch_name") or "main").strip()
    token = (data.get("github_token") or "").strip()
    app_id = data.get("application_id")

    if not token and app_id:
        app_obj = db.session.get(Application, int(app_id))
        if app_obj and can_access_application(current_user, app_obj) and app_obj.github_token_encrypted:
            token = decrypt_value(app_obj.github_token_encrypted)
    if not token:
        token = current_app.config.get("GITHUB_DEFAULT_TOKEN", "")

    gh = GitHubService(token=token)
    result = gh.inspect_repository(repo_url, branch)
    return jsonify(result), (200 if result["valid"] else 400)


# =============================================================================
# Environment Configuration Manager (SRS Module 9)
# =============================================================================
@api_bp.route("/applications/<int:app_id>/env", methods=["GET"])
@login_required
def list_env_vars(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    items = []
    for ev in app_obj.env_vars.order_by(EnvironmentConfiguration.variable_name.asc()).all():
        decrypted = decrypt_value(ev.encrypted_value)
        display = mask_value(decrypted, is_sensitive=ev.is_sensitive)
        items.append(ev.to_dict(decrypted_display=display))
    return jsonify({"env_vars": items})


@api_bp.route("/applications/<int:app_id>/env", methods=["POST"])
@login_required
def add_env_var(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    data = request.get_json(silent=True) or {}
    var_name = (data.get("variable_name") or "").strip().upper()
    value = data.get("value")
    if value is None:
        return _json_error("Variable value is required.")

    ok, msg = validate_env_var_name(var_name)
    if not ok:
        return _json_error(msg)

    is_sensitive = bool(data.get("is_sensitive", is_probably_sensitive_key(var_name)))
    existing = EnvironmentConfiguration.query.filter_by(application_id=app_obj.id, variable_name=var_name).first()
    if existing:
        existing.encrypted_value = encrypt_value(str(value))
        existing.is_sensitive = is_sensitive
        ev = existing
        action_label = "updated"
    else:
        ev = EnvironmentConfiguration(
            application_id=app_obj.id,
            variable_name=var_name,
            encrypted_value=encrypt_value(str(value)),
            is_sensitive=is_sensitive,
        )
        db.session.add(ev)
        action_label = "added"
    db.session.commit()

    # Never log the raw value!
    log_activity(
        activity=f"Environment variable '{var_name}' {action_label} for {app_obj.app_name}",
        activity_type="env_config_changed",
        application_id=app_obj.id,
    )
    return jsonify(
        {
            "env_var": ev.to_dict(decrypted_display=mask_value(str(value), is_sensitive=is_sensitive)),
            "message": f"Environment variable '{var_name}' {action_label}.",
        }
    ), (200 if action_label == "updated" else 201)


@api_bp.route("/applications/<int:app_id>/env/<int:env_id>", methods=["DELETE"])
@login_required
def delete_env_var(app_id: int, env_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    ev = EnvironmentConfiguration.query.filter_by(id=env_id, application_id=app_id).first_or_404()
    name = ev.variable_name
    db.session.delete(ev)
    db.session.commit()
    log_activity(
        activity=f"Deleted environment variable '{name}' from {app_obj.app_name}",
        activity_type="env_config_changed",
        application_id=app_obj.id,
    )
    return jsonify({"message": f"Variable '{name}' deleted."})


# =============================================================================
# Deployment Templates (SRS Module 5)
# =============================================================================
@api_bp.route("/templates", methods=["GET"])
@login_required
def list_templates():
    include_script = request.args.get("include_script") == "1"
    app_type = (request.args.get("type") or "").strip()
    q = DeploymentTemplate.query
    if app_type:
        q = q.filter_by(application_type=app_type)
    items = q.order_by(DeploymentTemplate.is_system.desc(), DeploymentTemplate.template_name.asc()).all()
    return jsonify({"templates": [t.to_dict(include_script=include_script) for t in items]})


@api_bp.route("/templates/<int:tpl_id>", methods=["GET"])
@login_required
def get_template(tpl_id: int):
    tpl = DeploymentTemplate.query.get_or_404(tpl_id)
    return jsonify({"template": tpl.to_dict(include_script=True)})


@api_bp.route("/templates", methods=["POST"])
@login_required
@admin_required
def create_template():
    data = request.get_json(silent=True) or {}
    name = (data.get("template_name") or "").strip()
    app_type = (data.get("application_type") or "").strip()
    description = (data.get("description") or "").strip()
    script_content = data.get("script_content") or ""
    version = (data.get("version") or "1.0.0").strip()
    if len(name) < 2:
        return _json_error("Template name is required.")
    if app_type not in APP_TYPES:
        return _json_error(f"Invalid application type. Choose from: {', '.join(APP_TYPES)}.")
    if DeploymentTemplate.query.filter_by(template_name=name).first():
        return _json_error("A template with this name already exists.", 409)

    ok, port, msg = validate_port(data.get("default_port"), DEFAULT_PORTS.get(app_type, 80))
    if not ok:
        return _json_error(msg)

    req_files = data.get("required_files") or []
    if isinstance(req_files, str):
        req_files = [f.strip() for f in req_files.split(",") if f.strip()]
    packages = data.get("packages") or []
    if isinstance(packages, str):
        packages = [p.strip() for p in packages.split(",") if p.strip()]

    tpl = DeploymentTemplate(
        template_name=name,
        application_type=app_type,
        description=description,
        script_content=script_content,
        version=version,
        status="active",
        is_system=False,
        default_port=port,
        required_files_json=json.dumps(req_files),
        packages_json=json.dumps(packages),
        created_by=current_user.id,
    )
    db.session.add(tpl)
    db.session.commit()
    log_activity(f"Created custom template '{tpl.template_name}' v{tpl.version}", "template_changed")
    return jsonify({"template": tpl.to_dict(include_script=True), "message": "Template created."}), 201


@api_bp.route("/templates/<int:tpl_id>", methods=["PUT"])
@login_required
@admin_required
def update_template(tpl_id: int):
    tpl = DeploymentTemplate.query.get_or_404(tpl_id)
    data = request.get_json(silent=True) or {}
    if "template_name" in data and (data["template_name"] or "").strip():
        tpl.template_name = data["template_name"].strip()
    if "description" in data:
        tpl.description = (data["description"] or "").strip()
    if "version" in data and (data["version"] or "").strip():
        tpl.version = data["version"].strip()
    if "script_content" in data:
        tpl.script_content = data["script_content"]
    if "status" in data and data["status"] in ("active", "disabled"):
        tpl.status = data["status"]
    if "default_port" in data:
        ok, port, msg = validate_port(data["default_port"], tpl.default_port)
        if not ok:
            return _json_error(msg)
        tpl.default_port = port
    if "required_files" in data:
        rf = data["required_files"]
        if isinstance(rf, str):
            rf = [x.strip() for x in rf.split(",") if x.strip()]
        tpl.required_files_json = json.dumps(rf)
    if "packages" in data:
        pk = data["packages"]
        if isinstance(pk, str):
            pk = [x.strip() for x in pk.split(",") if x.strip()]
        tpl.packages_json = json.dumps(pk)

    db.session.commit()
    log_activity(f"Updated template '{tpl.template_name}' v{tpl.version} ({tpl.status})", "template_changed")
    return jsonify({"template": tpl.to_dict(include_script=True), "message": "Template updated."})


@api_bp.route("/templates/<int:tpl_id>", methods=["DELETE"])
@login_required
@admin_required
def delete_template(tpl_id: int):
    tpl = DeploymentTemplate.query.get_or_404(tpl_id)
    if tpl.is_system:
        return _json_error("Predefined system templates cannot be deleted; disable them instead.", 400)
    name = tpl.template_name
    db.session.delete(tpl)
    db.session.commit()
    log_activity(f"Deleted custom template '{name}'", "template_changed")
    return jsonify({"message": f"Template '{name}' deleted."})


# =============================================================================
# Pre-Deployment Validation (SRS Module 6)
# =============================================================================
@api_bp.route("/validate", methods=["POST"])
@login_required
def validate_deployment():
    data = request.get_json(silent=True) or {}
    app_id = data.get("application_id")
    if not app_id:
        return _json_error("application_id is required.")
    app_obj = db.session.get(Application, int(app_id))
    if not app_obj:
        return _json_error("Application not found.", 404)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)

    tpl = db.session.get(DeploymentTemplate, int(data["template_id"])) if data.get("template_id") else app_obj.template
    result = run_pre_deployment_validation(
        app_obj=app_obj,
        template=tpl,
        region=data.get("region"),
        instance_type=data.get("instance_type"),
        allowed_ssh_cidr=data.get("allowed_ssh_cidr"),
        branch=data.get("branch"),
    )
    return jsonify(result)


# =============================================================================
# Deployments, History, Comparison & Logs (SRS Modules 8, 10, 12)
# =============================================================================
@api_bp.route("/deployments", methods=["GET"])
@login_required
def list_deployments():
    q = _scoped_deployments_query()
    app_id = request.args.get("application_id", type=int)
    status = (request.args.get("status") or "").strip()
    search = (request.args.get("search") or "").strip()

    if app_id:
        q = q.filter(Deployment.application_id == app_id)
    if status:
        q = q.filter(Deployment.deployment_status == status)
    if search:
        like = f"%{search}%"
        q = q.join(Application, Deployment.application_id == Application.id, isouter=True).filter(
            db.or_(
                Application.app_name.ilike(like),
                Deployment.instance_id.ilike(like),
                Deployment.commit_id.ilike(like),
                Deployment.repository_branch.ilike(like),
            )
        )
    deps = q.order_by(Deployment.deployed_at.desc()).limit(200).all()
    return jsonify({"deployments": [d.to_dict() for d in deps]})


@api_bp.route("/deployments", methods=["POST"])
@login_required
def trigger_deployment():
    data = request.get_json(silent=True) or {}
    app_id = data.get("application_id")
    if not app_id:
        return _json_error("application_id is required.")
    app_obj = db.session.get(Application, int(app_id))
    if not app_obj:
        return _json_error("Application not found.", 404)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)

    tpl_id = data.get("template_id") or app_obj.template_id
    tpl = db.session.get(DeploymentTemplate, int(tpl_id)) if tpl_id else None
    if not tpl or tpl.status != "active":
        return _json_error("Please select an active deployment template.")

    region = (data.get("region") or PlatformSetting.get_value("aws_default_region", "us-east-1")).strip()
    instance_type = (data.get("instance_type") or "t3.micro").strip()
    ami_id = (data.get("ami_id") or "ami-ubuntu-2204-lts").strip()
    storage_gb = max(8, min(500, int(data.get("storage_gb") or 20)))
    branch = (data.get("branch") or app_obj.branch_name or "main").strip()
    allowed_ssh_cidr = (
        data.get("allowed_ssh_cidr")
        or PlatformSetting.get_value("allowed_ssh_cidr", current_app.config.get("ALLOWED_SSH_CIDR", "203.0.113.10/32"))
    ).strip()

    cidr_ok, cidr_msg = validate_ssh_cidr(allowed_ssh_cidr)
    if not cidr_ok:
        return _json_error(cidr_msg)

    # Mandatory pre-deployment gate before queueing AWS provisioning
    run_async = not current_app.config.get("TESTING", False)
    if data.get("skip_sync_check") is False:
        validation = run_pre_deployment_validation(
            app_obj=app_obj,
            template=tpl,
            region=region,
            instance_type=instance_type,
            allowed_ssh_cidr=allowed_ssh_cidr,
            branch=branch,
        )
        if not validation["can_deploy"]:
            return _json_error("Mandatory pre-deployment validation failed.", 400, validation=validation)

    dep, err = start_deployment(
        app_obj=app_obj,
        user=current_user,
        template=tpl,
        region=region,
        instance_type=instance_type,
        ami_id=ami_id,
        storage_gb=storage_gb,
        branch=branch,
        allowed_ssh_cidr=allowed_ssh_cidr,
        run_async=run_async,
    )
    if err:
        return _json_error(err, 409)
    return jsonify({"deployment": dep.to_dict(), "message": "Deployment started."}), 202


@api_bp.route("/deployments/<int:deployment_id>", methods=["GET"])
@login_required
def get_deployment(deployment_id: int):
    dep = Deployment.query.get_or_404(deployment_id)
    if not can_manage_deployment(current_user, dep):
        return _json_error("Access Denied.", 403)
    return jsonify({"deployment": dep.to_dict()})


@api_bp.route("/deployments/<int:deployment_id>/logs", methods=["GET"])
@login_required
def get_deployment_logs(deployment_id: int):
    dep = Deployment.query.get_or_404(deployment_id)
    if not can_manage_deployment(current_user, dep):
        return _json_error("Access Denied.", 403)
    level = (request.args.get("level") or "").strip().upper()
    search = (request.args.get("search") or "").strip()
    q = dep.logs
    if level in ("INFO", "WARNING", "ERROR", "SUCCESS"):
        q = q.filter_by(log_level=level)
    if search:
        q = q.filter(DeploymentLog.log_content.ilike(f"%{search}%"))
    logs = [l.to_dict() for l in q.all()]
    return jsonify({"deployment_status": dep.deployment_status, "progress_pct": dep.progress_pct, "current_step": dep.current_step, "logs": logs})


@api_bp.route("/deployments/<int:deployment_id>/logs/download", methods=["GET"])
@login_required
def download_deployment_logs(deployment_id: int):
    dep = Deployment.query.get_or_404(deployment_id)
    if not can_manage_deployment(current_user, dep):
        return _json_error("Access Denied.", 403)
    lines = [
        f"# DeployEase Deployment #{dep.id} Logs ({dep.application.app_name})",
        f"# Status: {dep.deployment_status} | Region: {dep.region} | Instance: {dep.instance_id or 'N/A'} | Mode: {'MOCK' if dep.is_mock else 'LIVE'}",
        "",
    ]
    for l in dep.logs.all():
        ts = l.created_at.strftime("%Y-%m-%d %H:%M:%S") if l.created_at else ""
        lines.append(f"[{ts}] [{l.log_level:<7}] [{l.stage or 'system'}] {l.log_content}")
    content = "\n".join(lines)
    return Response(
        content,
        mimetype="text/plain",
        headers={"Content-Disposition": f"attachment; filename=deployease-deployment-{dep.id}.log"},
    )


@api_bp.route("/deployments/compare", methods=["GET"])
@login_required
def compare_deployments():
    id_a = request.args.get("a", type=int)
    id_b = request.args.get("b", type=int)
    if not id_a or not id_b:
        return _json_error("Select two deployment IDs (a and b) to compare.")
    dep_a = db.session.get(Deployment, id_a)
    dep_b = db.session.get(Deployment, id_b)
    if not dep_a or not dep_b:
        return _json_error("One or both deployments were not found.", 404)
    if not (can_manage_deployment(current_user, dep_a) and can_manage_deployment(current_user, dep_b)):
        return _json_error("Access Denied.", 403)
    if dep_a.application_id != dep_b.application_id:
        return _json_error("Compare deployments belonging to the same application.")

    keys_a = set(dep_a.env_keys)
    keys_b = set(dep_b.env_keys)
    diff = [
        {"field": "Deployment Date", "a": dep_a.deployed_at.isoformat() if dep_a.deployed_at else "-", "b": dep_b.deployed_at.isoformat() if dep_b.deployed_at else "-"},
        {"field": "Status", "a": dep_a.deployment_status, "b": dep_b.deployment_status},
        {"field": "Branch", "a": dep_a.repository_branch, "b": dep_b.repository_branch},
        {"field": "Commit ID", "a": dep_a.commit_id or "-", "b": dep_b.commit_id or "-"},
        {"field": "Template", "a": dep_a.template.template_name if dep_a.template else "-", "b": dep_b.template.template_name if dep_b.template else "-"},
        {"field": "Instance Type", "a": dep_a.instance_type, "b": dep_b.instance_type},
        {"field": "AWS Region", "a": dep_a.region, "b": dep_b.region},
        {"field": "EC2 Instance ID", "a": dep_a.instance_id or "-", "b": dep_b.instance_id or "-"},
        {"field": "Duration (sec)", "a": dep_a.deployment_duration, "b": dep_b.deployment_duration},
        {"field": "Env Variable Keys", "a": ", ".join(sorted(keys_a)) or "(none)", "b": ", ".join(sorted(keys_b)) or "(none)"},
    ]
    return jsonify(
        {
            "deployment_a": dep_a.to_dict(),
            "deployment_b": dep_b.to_dict(),
            "differences": diff,
            "env_keys_added": sorted(keys_b - keys_a),
            "env_keys_removed": sorted(keys_a - keys_b),
        }
    )


# =============================================================================
# One-Click Rollback (SRS Module 11)
# =============================================================================
@api_bp.route("/deployments/<int:deployment_id>/rollback", methods=["POST"])
@login_required
def rollback_deployment(deployment_id: int):
    target = Deployment.query.get_or_404(deployment_id)
    app_obj = target.application
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    run_async = not current_app.config.get("TESTING", False)
    record, err = initiate_rollback(app_obj, target, current_user, run_async=run_async)
    if err:
        return _json_error(err, 409)
    return jsonify({"rollback": record.to_dict(), "message": "Rollback initiated."}), 202


@api_bp.route("/rollbacks", methods=["GET"])
@login_required
def list_rollbacks():
    q = RollbackRecord.query
    if not current_user.is_admin:
        q = q.join(Application, RollbackRecord.application_id == Application.id).filter(
            Application.created_by == current_user.id
        )
    records = q.order_by(RollbackRecord.created_at.desc()).limit(50).all()
    return jsonify({"rollbacks": [r.to_dict() for r in records]})


# =============================================================================
# Server & Application Management (SRS Module 14 — Separated Controls)
# =============================================================================
@api_bp.route("/applications/<int:app_id>/service/<action>", methods=["POST"])
@login_required
def app_service_action(app_id: int, action: str):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    if action not in ("start", "stop", "restart"):
        return _json_error("Invalid application service action. Use start, stop, or restart.")

    if not app_obj.active_deployment:
        return _json_error("Application has no active deployment yet.", 409)

    if action == "start":
        app_obj.service_status = "Running"
        app_obj.status = "Running"
    elif action == "stop":
        # Note per SRS: Stopping app service does NOT stop its EC2 instance!
        app_obj.service_status = "Stopped"
        app_obj.status = "Stopped"
    else:
        app_obj.service_status = "Running"
        app_obj.status = "Running"
    db.session.commit()

    check_application_health(app_obj)
    notify_user(
        user_id=current_user.id,
        title=f"App Service {action.title()}: {app_obj.app_name}",
        message=f"Application service {action} completed (EC2 instance unchanged).",
        notification_type="info",
        application_id=app_obj.id,
    )
    log_activity(
        activity=f"App service {action} executed for {app_obj.app_name}",
        activity_type="app_service_operation",
        application_id=app_obj.id,
    )
    return jsonify({"application": app_obj.to_dict(), "message": f"Application service {action} completed."})


@api_bp.route("/instances/<instance_id>/<action>", methods=["POST"])
@login_required
def ec2_instance_action(instance_id: str, action: str):
    if action not in ("start", "stop", "reboot"):
        return _json_error("Invalid EC2 action. Use start, stop, or reboot.")
    res = ResourceTracking.query.filter_by(resource_id=instance_id, resource_type="EC2 Instance").first_or_404()
    if not current_user.is_admin and res.owner_id != current_user.id:
        return _json_error("Access Denied.", 403)
    if res.resource_status == "terminated":
        return _json_error("Cannot operate on a terminated EC2 instance.", 409)

    adapter = get_aws_adapter()
    if action == "start":
        adapter.start_instance(instance_id, res.region)
        res.resource_status = "running"
    elif action == "stop":
        adapter.stop_instance(instance_id, res.region)
        res.resource_status = "stopped"
        if res.application:
            res.application.status = "Stopped"
            res.application.service_status = "Stopped"
    else:
        adapter.reboot_instance(instance_id, res.region)
        res.resource_status = "running"
    db.session.commit()

    notify_user(
        user_id=current_user.id,
        title=f"EC2 Instance {action.title()}: {instance_id}",
        message=f"Instance state is now {res.resource_status}" + (" [MOCK AWS]" if adapter.is_mock else ""),
        notification_type="info",
        application_id=res.application_id,
    )
    log_activity(
        activity=f"EC2 {action} executed on {instance_id} -> {res.resource_status}",
        activity_type="ec2_operation",
        application_id=res.application_id,
    )
    return jsonify({"resource": res.to_dict(), "message": f"EC2 instance {action} completed."})


# =============================================================================
# Health Monitoring (SRS Module 13)
# =============================================================================
@api_bp.route("/monitoring", methods=["GET"])
@login_required
def monitoring_overview():
    apps = _scoped_apps_query().order_by(Application.app_name.asc()).all()
    rows = []
    for a in apps:
        active = a.active_deployment
        latest = a.latest_health
        history = [h.to_dict() for h in a.health_checks.order_by(HealthMonitoring.checked_at.desc()).limit(10).all()]
        rows.append(
            {
                "application_id": a.id,
                "app_name": a.app_name,
                "deployment_type": a.deployment_type,
                "app_status": a.status,
                "service_status": a.service_status,
                "app_url": active.app_url if active else None,
                "is_mock": active.is_mock if active else True,
                "health_status": latest.health_status if latest else "Unknown",
                "response_status": latest.response_status if latest else None,
                "response_time": round(latest.response_time, 1) if latest and latest.response_time is not None else None,
                "error_detail": latest.error_detail if latest else None,
                "last_checked": latest.checked_at.isoformat() if latest and latest.checked_at else None,
                "history": history,
            }
        )
    return jsonify({"monitors": rows})


@api_bp.route("/monitoring/<int:app_id>/check", methods=["POST"])
@login_required
def trigger_health_check(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    record = check_application_health(app_obj)
    return jsonify({"health": record.to_dict()})


# =============================================================================
# AWS Cost Estimation (SRS Module 15)
# =============================================================================
@api_bp.route("/costs", methods=["GET"])
@login_required
def cost_estimation():
    instances = _scoped_resources_query().filter(
        ResourceTracking.resource_type == "EC2 Instance",
        ResourceTracking.resource_status != "terminated",
    ).all()

    budget = float(
        PlatformSetting.get_value("monthly_budget_usd", str(current_app.config.get("MONTHLY_BUDGET_USD", 100.0)))
    )
    long_running_threshold = float(
        PlatformSetting.get_value(
            "long_running_hours_threshold", str(current_app.config.get("LONG_RUNNING_HOURS_THRESHOLD", 168))
        )
    )
    now = utcnow()
    rows = []
    total_accrued = 0.0
    total_hourly = 0.0
    total_monthly = 0.0
    warnings = []

    for r in instances:
        is_running = r.resource_status == "running"
        running_hours = max(0.0, (now - r.created_at).total_seconds() / 3600.0) if is_running else 0.0
        est = estimate_instance_cost(r.instance_type or "t3.micro", r.region, running_hours)
        env = r.application.environment if r.application else "unknown"
        long_running = is_running and running_hours >= long_running_threshold
        if long_running:
            warnings.append(f"{r.resource_id} ({r.application.app_name if r.application else 'Unmapped'}) has been running for {running_hours:.1f}h.")
        if is_running and env == "development" and running_hours >= 24:
            warnings.append(f"Development instance {r.resource_id} has been running over 24h — consider scheduling auto-stop.")

        if is_running:
            total_accrued += est["estimated_total"]
            total_hourly += est["hourly_rate"]
            total_monthly += est["monthly_estimate"]

        rows.append(
            {
                "resource_id": r.resource_id,
                "app_name": r.application.app_name if r.application else "Unmapped",
                "environment": env,
                "instance_type": r.instance_type or "t3.micro",
                "region": r.region,
                "status": r.resource_status,
                "is_mock": r.is_mock,
                "long_running": long_running,
                **est,
            }
        )

    budget_exceeded = total_monthly > budget
    if budget_exceeded:
        warnings.insert(0, f"Projected monthly EC2 cost (${total_monthly:.2f}) exceeds configured budget (${budget:.2f}).")

    return jsonify(
        {
            "instances": rows,
            "summary": {
                "total_hourly_usd": round(total_hourly, 4),
                "total_daily_usd": round(total_hourly * 24, 2),
                "total_monthly_usd": round(total_monthly, 2),
                "total_accrued_usd": round(total_accrued, 2),
                "monthly_budget_usd": budget,
                "budget_exceeded": budget_exceeded,
                "long_running_threshold_hours": long_running_threshold,
            },
            "warnings": warnings,
            "disclaimer": (
                "Cost figures are estimates computed using Estimated Cost = Hourly Instance Rate × Running Hours. "
                "They are NOT actual AWS billing amounts and exclude EBS storage, data transfer, snapshots, and taxes."
            ),
        }
    )


# =============================================================================
# Scheduled Server Management (SRS Module 16)
# =============================================================================
@api_bp.route("/schedules", methods=["GET"])
@login_required
def list_schedules():
    q = ScheduledTask.query
    if not current_user.is_admin:
        q = q.join(Application, ScheduledTask.application_id == Application.id).filter(
            Application.created_by == current_user.id
        )
    tasks = q.order_by(ScheduledTask.scheduled_date.asc(), ScheduledTask.scheduled_time.asc()).all()
    return jsonify({"schedules": [t.to_dict() for t in tasks]})


@api_bp.route("/schedules", methods=["POST"])
@login_required
def create_schedule():
    data = request.get_json(silent=True) or {}
    app_id = data.get("application_id")
    task_type = (data.get("task_type") or "").strip().lower()
    date_str = data.get("scheduled_date") or ""
    time_str = data.get("scheduled_time") or ""
    recurrence = (data.get("recurrence") or "once").strip().lower()

    if not app_id:
        return _json_error("Application is required.")
    app_obj = db.session.get(Application, int(app_id))
    if not app_obj or not can_access_application(current_user, app_obj):
        return _json_error("Application not found or access denied.", 403)
    if task_type not in ("start", "stop"):
        return _json_error("task_type must be 'start' or 'stop'.")
    if recurrence not in ("once", "daily", "weekdays"):
        recurrence = "once"

    instance_id = (data.get("instance_id") or "").strip()
    if not instance_id:
        active = app_obj.active_deployment
        instance_id = active.instance_id if active else ""
    if not instance_id:
        return _json_error("No EC2 instance is associated with this application yet.")

    try:
        sched_date = date.fromisoformat(date_str)
        sched_time = datetime.strptime(time_str, "%H:%M").time()
    except ValueError:
        return _json_error("Provide a valid date (YYYY-MM-DD) and time (HH:MM).")

    is_prod_stop = task_type == "stop" and app_obj.environment == "production"
    prod_auth = current_user.is_admin if is_prod_stop else True

    task = ScheduledTask(
        application_id=app_obj.id,
        instance_id=instance_id,
        task_type=task_type,
        scheduled_date=sched_date,
        scheduled_time=sched_time,
        recurrence=recurrence,
        is_enabled=True,
        production_authorized=prod_auth,
        authorized_by=current_user.id if (is_prod_stop and current_user.is_admin) else None,
        status="pending",
        created_by=current_user.id,
    )
    db.session.add(task)
    db.session.commit()

    log_activity(
        activity=f"Scheduled EC2 {task_type} for {app_obj.app_name} ({instance_id}) on {sched_date} {time_str}",
        activity_type="schedule_created",
        application_id=app_obj.id,
    )
    msg = "Schedule created."
    if is_prod_stop and not current_user.is_admin:
        msg = "Schedule created, awaiting Administrator authorization before production shutdown."
    return jsonify({"schedule": task.to_dict(), "message": msg}), 201


@api_bp.route("/schedules/<int:task_id>", methods=["PUT"])
@login_required
def update_schedule(task_id: int):
    task = ScheduledTask.query.get_or_404(task_id)
    if not can_access_application(current_user, task.application):
        return _json_error("Access Denied.", 403)
    data = request.get_json(silent=True) or {}
    if "scheduled_date" in data:
        task.scheduled_date = date.fromisoformat(data["scheduled_date"])
    if "scheduled_time" in data:
        task.scheduled_time = datetime.strptime(data["scheduled_time"], "%H:%M").time()
    if "task_type" in data and data["task_type"] in ("start", "stop"):
        task.task_type = data["task_type"]
    if "recurrence" in data and data["recurrence"] in ("once", "daily", "weekdays"):
        task.recurrence = data["recurrence"]
    if "is_enabled" in data:
        task.is_enabled = bool(data["is_enabled"])
    db.session.commit()
    return jsonify({"schedule": task.to_dict(), "message": "Schedule updated."})


@api_bp.route("/schedules/<int:task_id>/toggle", methods=["PATCH"])
@login_required
def toggle_schedule(task_id: int):
    task = ScheduledTask.query.get_or_404(task_id)
    if not can_access_application(current_user, task.application):
        return _json_error("Access Denied.", 403)
    task.is_enabled = not task.is_enabled
    db.session.commit()
    return jsonify({"schedule": task.to_dict(), "message": f"Schedule {'enabled' if task.is_enabled else 'disabled'}."})


@api_bp.route("/schedules/<int:task_id>/authorize", methods=["POST"])
@login_required
@admin_required
def authorize_production_schedule(task_id: int):
    task = ScheduledTask.query.get_or_404(task_id)
    task.production_authorized = True
    task.authorized_by = current_user.id
    db.session.commit()
    log_activity(f"Authorized production shutdown schedule #{task.id}", "permission_changed", application_id=task.application_id)
    return jsonify({"schedule": task.to_dict(), "message": "Production shutdown authorized."})


@api_bp.route("/schedules/<int:task_id>", methods=["DELETE"])
@login_required
def delete_schedule(task_id: int):
    task = ScheduledTask.query.get_or_404(task_id)
    if not can_access_application(current_user, task.application):
        return _json_error("Access Denied.", 403)
    db.session.delete(task)
    db.session.commit()
    return jsonify({"message": "Schedule deleted."})


# =============================================================================
# AWS Resource Management (SRS Module 17)
# =============================================================================
@api_bp.route("/resources", methods=["GET"])
@login_required
def list_resources():
    q = _scoped_resources_query()
    app_id = request.args.get("application_id", type=int)
    res_type = (request.args.get("type") or "").strip()
    show_terminated = request.args.get("include_terminated") == "1"

    if app_id:
        q = q.filter_by(application_id=app_id)
    if res_type:
        q = q.filter_by(resource_type=res_type)
    if not show_terminated:
        q = q.filter(~ResourceTracking.resource_status.in_(["terminated", "deleted"]))

    resources = q.order_by(ResourceTracking.created_at.desc()).all()
    return jsonify(
        {
            "resources": [r.to_dict() for r in resources],
            "unused_count": sum(1 for r in resources if r.is_unused),
        }
    )


# =============================================================================
# Environment Destruction (SRS Module 19)
# =============================================================================
@api_bp.route("/applications/<int:app_id>/destroy-preview", methods=["GET"])
@login_required
def destroy_preview(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    resources = app_obj.resources.filter(~ResourceTracking.resource_status.in_(["terminated", "deleted"])).all()
    shared = [r.to_dict() for r in resources if r.is_shared]
    removable = [r.to_dict() for r in resources if not r.is_shared]
    return jsonify(
        {
            "application": app_obj.to_dict(),
            "removable_resources": removable,
            "shared_protected_resources": shared,
            "confirmation_phrase": app_obj.app_name,
        }
    )


@api_bp.route("/applications/<int:app_id>/destroy", methods=["POST"])
@login_required
def destroy_environment(app_id: int):
    app_obj = Application.query.get_or_404(app_id)
    if not can_access_application(current_user, app_obj):
        return _json_error("Access Denied.", 403)
    if app_obj.environment == "production" and not current_user.is_admin:
        return _json_error("Only Administrators can destroy production environments.", 403)

    data = request.get_json(silent=True) or {}
    confirm_name = (data.get("confirm_name") or "").strip()
    if confirm_name != app_obj.app_name:
        return _json_error(f"Explicit confirmation required. Type '{app_obj.app_name}' to proceed.")

    adapter = get_aws_adapter()
    resources = app_obj.resources.filter(~ResourceTracking.resource_status.in_(["terminated", "deleted"])).all()
    terminated = []
    skipped_shared = []
    errors = []

    # Step 1: Stop application service
    app_obj.service_status = "Stopped"

    # Step 2: Terminate non-shared EC2 instances first
    for r in resources:
        if r.resource_type != "EC2 Instance":
            continue
        if r.is_shared:
            skipped_shared.append(r.resource_id)
            continue
        try:
            adapter.terminate_instance(r.resource_id, r.region)
            r.resource_status = "terminated"
            r.terminated_at = utcnow()
            terminated.append(r.resource_id)
        except Exception as exc:
            errors.append(f"{r.resource_id}: {str(exc)}")

    # Step 3: Delete unused platform-managed Security Groups
    for r in resources:
        if r.resource_type != "Security Group":
            continue
        if r.is_shared or not r.is_platform_managed:
            skipped_shared.append(r.resource_id)
            continue
        try:
            adapter.delete_security_group(r.resource_id, r.region)
            r.resource_status = "deleted"
            r.terminated_at = utcnow()
            terminated.append(r.resource_id)
        except Exception as exc:
            errors.append(f"{r.resource_id}: {str(exc)}")

    # Mark deployments as Destroyed and reset app state while preserving history
    for dep in app_obj.deployments.filter(Deployment.deployment_status.in_(["Running", "Failed", "Rolled Back"])).all():
        dep.deployment_status = "Destroyed"
    app_obj.status = "Not Deployed"
    app_obj.current_deployment_id = None
    db.session.commit()

    notify_user(
        user_id=current_user.id,
        title=f"Environment Destroyed: {app_obj.app_name}",
        message=f"Removed {len(terminated)} resource(s); protected {len(skipped_shared)} shared resource(s).",
        notification_type="warning",
        application_id=app_obj.id,
        also_admins=True,
    )
    log_activity(
        activity=f"Destroyed environment for {app_obj.app_name} ({len(terminated)} resources removed)",
        activity_type="environment_destroyed",
        application_id=app_obj.id,
        status="WARNING" if errors else "SUCCESS",
        details={"terminated": terminated, "skipped_shared": skipped_shared, "errors": errors},
    )
    return jsonify(
        {
            "message": "Environment destruction completed.",
            "terminated_resources": terminated,
            "skipped_shared_resources": skipped_shared,
            "errors": errors,
        }
    )


# =============================================================================
# Notifications (SRS Module 12)
# =============================================================================
@api_bp.route("/notifications", methods=["GET"])
@login_required
def list_notifications():
    unread_only = request.args.get("unread") == "1"
    q = Notification.query.filter_by(user_id=current_user.id)
    if unread_only:
        q = q.filter_by(is_read=False)
    items = q.order_by(Notification.created_at.desc()).limit(50).all()
    unread_count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({"notifications": [n.to_dict() for n in items], "unread_count": unread_count})


@api_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notif_id: int):
    note = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    note.is_read = True
    db.session.commit()
    return jsonify({"notification": note.to_dict()})


@api_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify({"message": "All notifications marked as read."})


# =============================================================================
# Admin: Users, AWS Settings, Activity Logs (SRS Modules 1, 7, 18)
# =============================================================================
@api_bp.route("/admin/users", methods=["GET"])
@login_required
@admin_required
def admin_list_users():
    users = User.query.order_by(User.created_at.desc()).all()
    return jsonify({"users": [u.to_dict() for u in users]})


@api_bp.route("/admin/users/<int:user_id>", methods=["PATCH"])
@login_required
@admin_required
def admin_update_user(user_id: int):
    user = User.query.get_or_404(user_id)
    data = request.get_json(silent=True) or {}
    if user.id == current_user.id and data.get("is_active") is False:
        return _json_error("You cannot disable your own administrator account.")
    if user.id == current_user.id and data.get("role") == "developer":
        return _json_error("You cannot revoke your own administrator role.")

    changed = []
    if "role" in data and data["role"] in ("admin", "developer"):
        user.role = data["role"]
        changed.append(f"role={user.role}")
    if "is_active" in data:
        user.is_active = bool(data["is_active"])
        changed.append(f"active={user.is_active}")
    db.session.commit()
    log_activity(
        activity=f"Updated permissions for {user.email}: {', '.join(changed)}",
        activity_type="permission_changed",
    )
    return jsonify({"user": user.to_dict(), "message": "User updated."})


@api_bp.route("/admin/aws-settings", methods=["GET"])
@login_required
@admin_required
def admin_get_aws_settings():
    has_env_creds = bool(
        current_app.config.get("AWS_ACCESS_KEY_ID") and current_app.config.get("AWS_SECRET_ACCESS_KEY")
    )
    settings = {
        "aws_mock_mode": PlatformSetting.get_value(
            "aws_mock_mode", "true" if current_app.config.get("AWS_MOCK_MODE", True) else "false"
        )
        in ("true", "1", "yes"),
        "aws_default_region": PlatformSetting.get_value(
            "aws_default_region", current_app.config.get("AWS_DEFAULT_REGION", "us-east-1")
        ),
        "allowed_ssh_cidr": PlatformSetting.get_value(
            "allowed_ssh_cidr", current_app.config.get("ALLOWED_SSH_CIDR", "203.0.113.10/32")
        ),
        "health_check_interval_seconds": int(
            PlatformSetting.get_value(
                "health_check_interval_seconds",
                str(current_app.config.get("HEALTH_CHECK_INTERVAL_SECONDS", 45)),
            )
        ),
        "monthly_budget_usd": float(
            PlatformSetting.get_value(
                "monthly_budget_usd", str(current_app.config.get("MONTHLY_BUDGET_USD", 100.0))
            )
        ),
        "long_running_hours_threshold": float(
            PlatformSetting.get_value(
                "long_running_hours_threshold",
                str(current_app.config.get("LONG_RUNNING_HOURS_THRESHOLD", 168)),
            )
        ),
        "env_credentials_detected": has_env_creds,
    }
    return jsonify({"settings": settings})


@api_bp.route("/admin/aws-settings", methods=["PUT"])
@login_required
@admin_required
def admin_update_aws_settings():
    data = request.get_json(silent=True) or {}
    if "allowed_ssh_cidr" in data:
        ok, msg = validate_ssh_cidr(data["allowed_ssh_cidr"])
        if not ok:
            return _json_error(msg)
        PlatformSetting.set_value("allowed_ssh_cidr", data["allowed_ssh_cidr"].strip())
    if "aws_mock_mode" in data:
        PlatformSetting.set_value("aws_mock_mode", "true" if data["aws_mock_mode"] else "false")
    if "aws_default_region" in data:
        PlatformSetting.set_value("aws_default_region", data["aws_default_region"].strip())
    if "health_check_interval_seconds" in data:
        interval = max(30, min(300, int(data["health_check_interval_seconds"])))
        PlatformSetting.set_value("health_check_interval_seconds", str(interval))
    if "monthly_budget_usd" in data:
        budget = max(1.0, float(data["monthly_budget_usd"]))
        PlatformSetting.set_value("monthly_budget_usd", str(budget))
    if "long_running_hours_threshold" in data:
        hrs = max(1.0, float(data["long_running_hours_threshold"]))
        PlatformSetting.set_value("long_running_hours_threshold", str(hrs))
    db.session.commit()
    log_activity("Updated platform AWS & monitoring settings", "settings_updated")
    return jsonify({"message": "Platform AWS settings saved."})


@api_bp.route("/admin/activity", methods=["GET"])
@login_required
@admin_required
def admin_list_activity():
    q = ActivityLog.query
    activity_type = (request.args.get("type") or "").strip()
    search = (request.args.get("search") or "").strip()
    date_from = (request.args.get("from") or "").strip()
    date_to = (request.args.get("to") or "").strip()

    if activity_type:
        q = q.filter_by(activity_type=activity_type)
    if search:
        like = f"%{search}%"
        q = q.join(User, ActivityLog.user_id == User.id, isouter=True).filter(
            db.or_(ActivityLog.activity.ilike(like), User.email.ilike(like), User.name.ilike(like))
        )
    if date_from:
        try:
            q = q.filter(ActivityLog.created_at >= datetime.strptime(date_from, "%Y-%m-%d"))
        except ValueError:
            pass
    if date_to:
        try:
            q = q.filter(ActivityLog.created_at <= datetime.combine(datetime.strptime(date_to, "%Y-%m-%d").date(), dt_time.max))
        except ValueError:
            pass

    logs = q.order_by(ActivityLog.created_at.desc()).limit(250).all()
    return jsonify({"activities": [a.to_dict() for a in logs]})
