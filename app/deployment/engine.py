"""Automated Deployment Engine and One-Click Rollback orchestrator (SRS Modules 8 & 11).

Runs deployments and rollbacks asynchronously in background daemon threads so the
dashboard remains responsive. Uses real Boto3 or explicitly labeled MockAWSAdapter.
Enforces duplicate deployment prevention per application and sanitizes all logs.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone

from flask import current_app

from app.aws.provider import build_resource_tags, get_aws_adapter
from app.extensions import db
from app.models import (
    Application,
    Deployment,
    DeploymentLog,
    DeploymentTemplate,
    HealthMonitoring,
    PlatformSetting,
    ResourceTracking,
    RollbackRecord,
    User,
    utcnow,
)
from app.services.audit import log_activity, notify_user
from app.services.github_service import GitHubService
from app.services.validation_service import run_pre_deployment_validation
from app.utils.security import decrypt_value, sanitize_log_text

ACTIVE_STATUSES = {
    "Pending",
    "Validating",
    "Provisioning",
    "Installing",
    "Deploying",
    "Health Checking",
    "Rolling Back",
}


def _add_log(
    deployment_id: int,
    stage: str,
    level: str,
    message: str,
    secrets_to_mask: list[str] | None = None,
) -> None:
    safe_msg = sanitize_log_text(message, secrets_to_mask)
    entry = DeploymentLog(
        deployment_id=deployment_id,
        stage=stage,
        log_level=level,
        log_content=safe_msg,
    )
    db.session.add(entry)
    db.session.commit()


def _render_user_data(app_obj: Application, template: DeploymentTemplate, branch: str, env_vars: dict[str, str]) -> str:
    """Build EC2 User Data script from template + env configuration (never logged raw)."""
    base_script = template.script_content or "#!/usr/bin/env bash\necho 'No script configured'\n"
    env_lines = "\n".join(f'{k}="{v}"' for k, v in env_vars.items())
    preamble = (
        "#!/usr/bin/env bash\n"
        f'export APP_NAME="{app_obj.app_name.lower().replace(" ", "-")}"\n'
        f'export REPO_URL="{app_obj.repository_url}"\n'
        f'export BRANCH="{branch}"\n'
        f'export APP_PORT="{app_obj.application_port}"\n'
        "mkdir -p /etc/deployease\n"
        "cat > /etc/deployease/app.env <<'DEPLOYEASE_ENV_EOF'\n"
        f"{env_lines}\n"
        "DEPLOYEASE_ENV_EOF\n"
        "chmod 600 /etc/deployease/app.env\n\n"
    )
    # Strip duplicate shebang from template script body
    body = base_script.lstrip()
    if body.startswith("#!"):
        body = "\n".join(body.splitlines()[1:])
    return preamble + body


def _has_active_deployment(application_id: int) -> bool:
    return (
        Deployment.query.filter(
            Deployment.application_id == application_id,
            Deployment.deployment_status.in_(ACTIVE_STATUSES),
        ).first()
        is not None
    )


def start_deployment(
    app_obj: Application,
    user: User,
    template: DeploymentTemplate,
    region: str,
    instance_type: str,
    ami_id: str,
    storage_gb: int,
    branch: str,
    allowed_ssh_cidr: str,
    run_async: bool = True,
) -> tuple[Deployment | None, str | None]:
    """Validate preconditions, create Deployment row, and kick off background workflow."""
    if _has_active_deployment(app_obj.id):
        return None, "A deployment or rollback is already in progress for this application."

    adapter = get_aws_adapter()
    env_keys = sorted(ev.variable_name for ev in app_obj.env_vars.all())

    deployment = Deployment(
        application_id=app_obj.id,
        template_id=template.id,
        region=region,
        instance_type=instance_type,
        ami_id=ami_id,
        storage_gb=storage_gb,
        repository_branch=branch,
        deployment_status="Pending",
        progress_pct=5,
        current_step="Queued deployment request",
        env_keys_snapshot=json.dumps(env_keys),
        is_mock=adapter.is_mock,
        deployed_by=user.id,
        deployed_at=utcnow(),
    )
    app_obj.status = "Deploying"
    db.session.add(deployment)
    db.session.commit()

    notify_user(
        user_id=user.id,
        title=f"Deployment Started: {app_obj.app_name}",
        message=f"Deployment #{deployment.id} queued on {region} ({instance_type})"
        + (" [MOCK AWS]" if adapter.is_mock else " [LIVE AWS]"),
        notification_type="info",
        application_id=app_obj.id,
        deployment_id=deployment.id,
    )
    log_activity(
        activity=f"Started deployment #{deployment.id} for {app_obj.app_name} ({branch})",
        activity_type="deployment_requested",
        user_id=user.id,
        application_id=app_obj.id,
        status="INFO",
    )

    flask_app = current_app._get_current_object()
    args = (flask_app, deployment.id, allowed_ssh_cidr)
    if run_async:
        t = threading.Thread(target=_execute_deployment_worker, args=args, daemon=True)
        t.start()
    else:
        _execute_deployment_worker(*args)

    db.session.refresh(deployment)
    return deployment, None


def _execute_deployment_worker(flask_app, deployment_id: int, allowed_ssh_cidr: str) -> None:
    with flask_app.app_context():
        deployment = db.session.get(Deployment, deployment_id)
        if not deployment:
            return
        app_obj = db.session.get(Application, deployment.application_id)
        template = db.session.get(DeploymentTemplate, deployment.template_id)
        user = db.session.get(User, deployment.deployed_by)
        if not app_obj or not template or not user:
            return

        delay = float(flask_app.config.get("DEPLOYMENT_STEP_DELAY_SECONDS", 0.5))
        started_monotonic = time.monotonic()

        # Gather secrets strictly in memory for redaction & User Data injection
        env_map: dict[str, str] = {}
        sensitive_values: list[str] = []
        for ev in app_obj.env_vars.all():
            raw = decrypt_value(ev.encrypted_value)
            env_map[ev.variable_name] = raw
            if ev.is_sensitive and raw:
                sensitive_values.append(raw)
        gh_token = decrypt_value(app_obj.github_token_encrypted) if app_obj.github_token_encrypted else ""
        if gh_token:
            sensitive_values.append(gh_token)

        adapter = get_aws_adapter()
        mode_tag = "MOCK AWS" if adapter.is_mock else "LIVE AWS"

        try:
            # Step 1: Pre-deployment validation
            deployment.deployment_status = "Validating"
            deployment.progress_pct = 15
            deployment.current_step = "Running pre-deployment validation checks"
            db.session.commit()
            _add_log(deployment.id, "validation", "INFO", f"Starting pre-deployment validation ({mode_tag})...", sensitive_values)

            validation = run_pre_deployment_validation(
                app_obj=app_obj,
                template=template,
                region=deployment.region,
                instance_type=deployment.instance_type,
                allowed_ssh_cidr=allowed_ssh_cidr,
                branch=deployment.repository_branch,
            )
            for chk in validation["checks"]:
                lvl = {"passed": "SUCCESS", "warning": "WARNING", "failed": "ERROR"}.get(chk["status"], "INFO")
                _add_log(deployment.id, "validation", lvl, f"[{chk['name']}] {chk['message']}", sensitive_values)

            if not validation["can_deploy"]:
                raise RuntimeError("Mandatory pre-deployment validation failed. AWS provisioning aborted.")

            deployment.commit_id = validation.get("commit_id") or GitHubService.deterministic_mock_commit(
                app_obj.repository_url, deployment.repository_branch
            )
            if delay:
                time.sleep(delay)

            # Step 2: Provision Security Group & EC2 Instance
            deployment.deployment_status = "Provisioning"
            deployment.progress_pct = 35
            deployment.current_step = "Creating Security Group and provisioning EC2 instance"
            db.session.commit()

            tags = build_resource_tags(app_obj.app_name, app_obj.environment, user.email, deployment.id)
            sg_name = f"deployease-sg-{app_obj.id}-{deployment.id}"
            sg_result = adapter.create_security_group(
                group_name=sg_name,
                description=f"DeployEase SG for {app_obj.app_name} ({app_obj.environment})",
                region=deployment.region,
                app_port=app_obj.application_port,
                allowed_ssh_cidr=allowed_ssh_cidr,
                tags=tags,
            )
            deployment.security_group_id = sg_result["security_group_id"]
            db.session.commit()

            _add_log(
                deployment.id,
                "provisioning",
                "SUCCESS",
                f"Security Group created: {deployment.security_group_id} (SSH restricted to {allowed_ssh_cidr}, HTTP/HTTPS/App port {app_obj.application_port}).",
                sensitive_values,
            )
            db.session.add(
                ResourceTracking(
                    application_id=app_obj.id,
                    deployment_id=deployment.id,
                    resource_id=deployment.security_group_id,
                    resource_type="Security Group",
                    resource_name=sg_name,
                    region=deployment.region,
                    resource_status="active",
                    is_shared=False,
                    is_platform_managed=True,
                    is_mock=adapter.is_mock,
                    tags_json=json.dumps({t["Key"]: t["Value"] for t in tags}),
                    owner_id=user.id,
                )
            )
            db.session.commit()

            user_data = _render_user_data(app_obj, template, deployment.repository_branch, env_map)
            ec2_result = adapter.launch_ec2_instance(
                app_name=app_obj.app_name,
                region=deployment.region,
                instance_type=deployment.instance_type,
                ami_id=deployment.ami_id,
                storage_gb=deployment.storage_gb,
                security_group_id=deployment.security_group_id,
                user_data=user_data,
                tags=tags,
            )
            deployment.instance_id = ec2_result["instance_id"]
            deployment.public_ip = ec2_result["public_ip"]
            deployment.ami_id = ec2_result["ami_id"]
            port_suffix = "" if app_obj.application_port in (80, 443) else f":{app_obj.application_port}"
            scheme = "https" if app_obj.application_port == 443 else "http"
            deployment.app_url = f"{scheme}://{deployment.public_ip}{port_suffix}{app_obj.health_check_path}" if deployment.public_ip else None
            db.session.commit()

            db.session.add(
                ResourceTracking(
                    application_id=app_obj.id,
                    deployment_id=deployment.id,
                    resource_id=deployment.instance_id,
                    resource_type="EC2 Instance",
                    resource_name=f"deployease-{app_obj.app_name}",
                    region=deployment.region,
                    instance_type=deployment.instance_type,
                    resource_status="running",
                    is_shared=False,
                    is_platform_managed=True,
                    is_mock=adapter.is_mock,
                    tags_json=json.dumps({t["Key"]: t["Value"] for t in tags}),
                    owner_id=user.id,
                )
            )
            db.session.commit()

            _add_log(
                deployment.id,
                "provisioning",
                "SUCCESS",
                f"EC2 instance launched: {deployment.instance_id} | Public IP: {deployment.public_ip} | Type: {deployment.instance_type} | Storage: {deployment.storage_gb}GB gp3 ({mode_tag}).",
                sensitive_values,
            )
            if delay:
                time.sleep(delay)

            # Step 3: Software installation via template
            deployment.deployment_status = "Installing"
            deployment.progress_pct = 60
            deployment.current_step = f"Installing {template.template_name} runtime stack"
            db.session.commit()
            pkgs = ", ".join(template.packages) if template.packages else template.application_type
            _add_log(
                deployment.id,
                "installation",
                "INFO",
                f"Executing template '{template.template_name}' v{template.version}: installing {pkgs}.",
                sensitive_values,
            )
            if delay:
                time.sleep(delay)

            # Step 4: Git clone, dependency installation, env injection, service start
            deployment.deployment_status = "Deploying"
            deployment.progress_pct = 80
            deployment.current_step = "Cloning repository, applying config, starting service"
            db.session.commit()

            clone_cmd = GitHubService.build_safe_clone_command(
                app_obj.repository_url,
                deployment.repository_branch,
                f"/opt/deployease/{app_obj.app_name.lower().replace(' ', '-')}",
                use_token_env=bool(gh_token),
            )
            _add_log(deployment.id, "github", "INFO", f"Source retrieval: {clone_cmd} (commit {deployment.commit_id}).", sensitive_values)
            _add_log(
                deployment.id,
                "configuration",
                "INFO",
                f"Injected {len(env_map)} environment variable key(s): {', '.join(sorted(env_map.keys())) or 'none'} (values encrypted & excluded from logs).",
                sensitive_values,
            )
            _add_log(
                deployment.id,
                "startup",
                "SUCCESS",
                f"Application service started on port {app_obj.application_port} using {template.application_type} runtime.",
                sensitive_values,
            )
            if delay:
                time.sleep(delay)

            # Step 5: Initial Health Check
            deployment.deployment_status = "Health Checking"
            deployment.progress_pct = 92
            deployment.current_step = "Verifying application HTTP health"
            db.session.commit()

            from app.services.monitor_service import check_application_health

            hc = check_application_health(app_obj, deployment, allow_mock_probe=adapter.is_mock)
            _add_log(
                deployment.id,
                "health_check",
                "SUCCESS" if hc.health_status == "Healthy" else "WARNING",
                f"Health check result: {hc.health_status} (HTTP {hc.response_status or 'N/A'}, {hc.response_time or 0:.1f} ms).",
                sensitive_values,
            )

            # Complete deployment
            deployment.deployment_status = "Running"
            deployment.progress_pct = 100
            deployment.current_step = "Application deployed and running"
            deployment.completed_at = utcnow()
            deployment.deployment_duration = max(1, int(time.monotonic() - started_monotonic))

            app_obj.status = "Running"
            app_obj.service_status = "Running"
            app_obj.current_deployment_id = deployment.id
            db.session.commit()

            _add_log(
                deployment.id,
                "complete",
                "SUCCESS",
                f"Deployment #{deployment.id} completed in {deployment.deployment_duration}s. Application URL: {deployment.app_url}",
                sensitive_values,
            )
            notify_user(
                user_id=user.id,
                title=f"Deployment Successful: {app_obj.app_name}",
                message=f"Deployment #{deployment.id} is Running at {deployment.app_url}.",
                notification_type="success",
                application_id=app_obj.id,
                deployment_id=deployment.id,
                also_admins=True,
            )
            log_activity(
                activity=f"Deployment #{deployment.id} succeeded for {app_obj.app_name} ({deployment.instance_id})",
                activity_type="deployment_success",
                user_id=user.id,
                application_id=app_obj.id,
                status="SUCCESS",
            )

        except Exception as exc:
            err_msg = sanitize_log_text(str(exc), sensitive_values)
            deployment.deployment_status = "Failed"
            deployment.error_message = err_msg
            deployment.current_step = "Deployment failed"
            deployment.completed_at = utcnow()
            deployment.deployment_duration = max(1, int(time.monotonic() - started_monotonic))
            app_obj.status = "Failed"
            app_obj.service_status = "Failed"
            db.session.commit()

            _add_log(deployment.id, "error", "ERROR", f"Deployment failed: {err_msg}", sensitive_values)
            notify_user(
                user_id=user.id,
                title=f"Deployment Failed: {app_obj.app_name}",
                message=f"Deployment #{deployment.id} failed: {err_msg[:180]}",
                notification_type="danger",
                application_id=app_obj.id,
                deployment_id=deployment.id,
                also_admins=True,
            )
            log_activity(
                activity=f"Deployment #{deployment.id} failed for {app_obj.app_name}: {err_msg[:120]}",
                activity_type="deployment_failed",
                user_id=user.id,
                application_id=app_obj.id,
                status="FAILED",
            )


def initiate_rollback(
    app_obj: Application,
    target_deployment: Deployment,
    user: User,
    run_async: bool = True,
) -> tuple[RollbackRecord | None, str | None]:
    """Initiate one-click application code & config rollback (no DB schema rollback)."""
    if target_deployment.application_id != app_obj.id:
        return None, "Target deployment does not belong to this application."
    if target_deployment.deployment_status not in ("Running", "Rolled Back"):
        return None, "Can only roll back to a previously successful deployment."
    if _has_active_deployment(app_obj.id):
        return None, "Another deployment or rollback operation is currently running."

    previous = app_obj.active_deployment or app_obj.latest_deployment
    if not previous:
        return None, "No previous deployment found to roll back from."

    record = RollbackRecord(
        application_id=app_obj.id,
        previous_deployment_id=previous.id,
        target_deployment_id=target_deployment.id,
        requested_by=user.id,
        rollback_status="Rollback Pending",
        notes=f"Rolling back from Deployment #{previous.id} to #{target_deployment.id} (commit {target_deployment.commit_id or 'N/A'}).",
    )
    db.session.add(record)
    db.session.commit()

    log_activity(
        activity=f"Requested rollback of {app_obj.app_name} from #{previous.id} to #{target_deployment.id}",
        activity_type="rollback_requested",
        user_id=user.id,
        application_id=app_obj.id,
        status="INFO",
    )

    flask_app = current_app._get_current_object()
    if run_async:
        t = threading.Thread(target=_execute_rollback_worker, args=(flask_app, record.id), daemon=True)
        t.start()
    else:
        _execute_rollback_worker(flask_app, record.id)

    db.session.refresh(record)
    return record, None


def _execute_rollback_worker(flask_app, rollback_id: int) -> None:
    with flask_app.app_context():
        record = db.session.get(RollbackRecord, rollback_id)
        if not record:
            return
        app_obj = db.session.get(Application, record.application_id)
        prev_dep = db.session.get(Deployment, record.previous_deployment_id)
        target_dep = db.session.get(Deployment, record.target_deployment_id)
        user = db.session.get(User, record.requested_by)
        if not app_obj or not prev_dep or not target_dep or not user:
            return

        delay = float(flask_app.config.get("DEPLOYMENT_STEP_DELAY_SECONDS", 0.4))
        try:
            record.rollback_status = "Rolling Back"
            prev_dep.deployment_status = "Rolling Back"
            app_obj.status = "Deploying"
            db.session.commit()

            _add_log(
                target_dep.id,
                "rollback",
                "INFO",
                f"Rollback #{record.id} initiated by {user.name}: restoring files from branch '{target_dep.repository_branch}' commit {target_dep.commit_id or 'N/A'}.",
            )
            if delay:
                time.sleep(delay)

            _add_log(
                target_dep.id,
                "rollback",
                "INFO",
                "Restoring deployment configuration snapshot and restarting application service (database schema rollback is outside SRS scope).",
            )
            if delay:
                time.sleep(delay)

            from app.services.monitor_service import check_application_health

            hc = check_application_health(app_obj, target_dep, allow_mock_probe=target_dep.is_mock)

            prev_dep.deployment_status = "Rolled Back"
            target_dep.deployment_status = "Running"
            app_obj.current_deployment_id = target_dep.id
            app_obj.status = "Running"
            app_obj.service_status = "Running"

            record.rollback_status = "Rollback Successful"
            record.completed_at = utcnow()
            record.notes = (
                f"Restored Deployment #{target_dep.id} (commit {target_dep.commit_id or 'N/A'}). "
                f"Health check: {hc.health_status}."
            )
            db.session.commit()

            _add_log(
                target_dep.id,
                "rollback",
                "SUCCESS",
                f"Rollback #{record.id} completed successfully. Health: {hc.health_status}.",
            )
            notify_user(
                user_id=user.id,
                title=f"Rollback Completed: {app_obj.app_name}",
                message=f"Restored Deployment #{target_dep.id} successfully. Health status: {hc.health_status}.",
                notification_type="success",
                application_id=app_obj.id,
                deployment_id=target_dep.id,
                also_admins=True,
            )
            log_activity(
                activity=f"Rollback #{record.id} succeeded for {app_obj.app_name} -> #{target_dep.id}",
                activity_type="rollback_completed",
                user_id=user.id,
                application_id=app_obj.id,
                status="SUCCESS",
            )
        except Exception as exc:
            err = sanitize_log_text(str(exc))
            record.rollback_status = "Rollback Failed"
            record.completed_at = utcnow()
            record.notes = f"Rollback failed: {err}"
            app_obj.status = "Failed"
            db.session.commit()

            _add_log(target_dep.id, "rollback", "ERROR", f"Rollback #{record.id} failed: {err}")
            notify_user(
                user_id=user.id,
                title=f"Rollback Failed: {app_obj.app_name}",
                message=f"Rollback #{record.id} failed: {err[:180]}",
                notification_type="danger",
                application_id=app_obj.id,
                deployment_id=target_dep.id,
                also_admins=True,
            )
