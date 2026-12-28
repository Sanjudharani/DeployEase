"""Database models aligned with DeployEase SRS Section 6."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# 6.1 Users Table
class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(190), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), nullable=False, default="developer", index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    reset_token_hash = db.Column(db.String(255), nullable=True)
    reset_token_expires_at = db.Column(db.DateTime, nullable=True)
    last_login_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    applications = db.relationship("Application", backref="owner", lazy="dynamic")
    deployments = db.relationship("Deployment", backref="deployer", lazy="dynamic")
    notifications = db.relationship("Notification", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    activity_logs = db.relationship("ActivityLog", backref="user", lazy="dynamic")

    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password, method="scrypt")

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password_hash, raw_password)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def role_label(self) -> str:
        return "Administrator" if self.is_admin else "Developer"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "role": self.role,
            "role_label": self.role_label,
            "is_active": self.is_active,
            "last_login_at": self.last_login_at.isoformat() if self.last_login_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.3 Deployment Templates Table
class DeploymentTemplate(db.Model):
    __tablename__ = "deployment_templates"

    id = db.Column(db.Integer, primary_key=True)
    template_name = db.Column(db.String(120), unique=True, nullable=False)
    application_type = db.Column(db.String(64), nullable=False, index=True)
    description = db.Column(db.Text, nullable=True)
    script_path = db.Column(db.String(255), nullable=True)
    script_content = db.Column(db.Text, nullable=True)
    version = db.Column(db.String(32), nullable=False, default="1.0.0")
    status = db.Column(db.String(32), nullable=False, default="active", index=True)
    is_system = db.Column(db.Boolean, nullable=False, default=False)
    default_port = db.Column(db.Integer, nullable=False, default=80)
    required_files_json = db.Column(db.Text, nullable=True)
    packages_json = db.Column(db.Text, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    @property
    def required_files(self) -> list[str]:
        try:
            return json.loads(self.required_files_json) if self.required_files_json else []
        except (ValueError, TypeError):
            return []

    @property
    def packages(self) -> list[str]:
        try:
            return json.loads(self.packages_json) if self.packages_json else []
        except (ValueError, TypeError):
            return []

    def to_dict(self, include_script: bool = False) -> dict:
        data = {
            "id": self.id,
            "template_name": self.template_name,
            "application_type": self.application_type,
            "description": self.description,
            "script_path": self.script_path,
            "version": self.version,
            "status": self.status,
            "is_system": self.is_system,
            "default_port": self.default_port,
            "required_files": self.required_files,
            "packages": self.packages,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_script:
            data["script_content"] = self.script_content or ""
        return data


# 6.2 Applications Table
class Application(db.Model):
    __tablename__ = "applications"

    id = db.Column(db.Integer, primary_key=True)
    app_name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=True)
    repository_url = db.Column(db.Text, nullable=False)
    branch_name = db.Column(db.String(120), nullable=False, default="main")
    deployment_type = db.Column(db.String(64), nullable=False, index=True)
    template_id = db.Column(
        db.Integer, db.ForeignKey("deployment_templates.id", ondelete="SET NULL"), nullable=True
    )
    application_port = db.Column(db.Integer, nullable=False, default=80)
    status = db.Column(db.String(32), nullable=False, default="Registered", index=True)
    environment = db.Column(db.String(32), nullable=False, default="development")
    github_token_encrypted = db.Column(db.Text, nullable=True)
    health_check_path = db.Column(db.String(120), nullable=False, default="/")
    service_status = db.Column(db.String(32), nullable=False, default="Stopped")
    current_deployment_id = db.Column(db.Integer, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    template = db.relationship("DeploymentTemplate", foreign_keys=[template_id])
    deployments = db.relationship(
        "Deployment",
        backref="application",
        lazy="dynamic",
        cascade="all, delete-orphan",
        order_by="Deployment.deployed_at.desc()",
    )
    env_vars = db.relationship(
        "EnvironmentConfiguration",
        backref="application",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )
    health_checks = db.relationship(
        "HealthMonitoring",
        backref="application",
        lazy="dynamic",
        cascade="all, delete-orphan",
        order_by="HealthMonitoring.checked_at.desc()",
    )
    scheduled_tasks = db.relationship(
        "ScheduledTask",
        backref="application",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )
    resources = db.relationship(
        "ResourceTracking",
        backref="application",
        lazy="dynamic",
    )
    rollback_records = db.relationship(
        "RollbackRecord",
        backref="application",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )

    @property
    def latest_deployment(self):
        return self.deployments.order_by(Deployment.id.desc()).first()

    @property
    def active_deployment(self):
        if self.current_deployment_id:
            return db.session.get(Deployment, self.current_deployment_id)
        return self.deployments.filter_by(deployment_status="Running").order_by(Deployment.id.desc()).first()

    @property
    def latest_health(self):
        return self.health_checks.order_by(HealthMonitoring.checked_at.desc()).first()

    @property
    def has_github_token(self) -> bool:
        return bool(self.github_token_encrypted)

    def to_dict(self) -> dict:
        active = self.active_deployment or self.latest_deployment
        health = self.latest_health
        return {
            "id": self.id,
            "app_name": self.app_name,
            "description": self.description,
            "repository_url": self.repository_url,
            "branch_name": self.branch_name,
            "deployment_type": self.deployment_type,
            "template_id": self.template_id,
            "template_name": self.template.template_name if self.template else None,
            "application_port": self.application_port,
            "status": self.status,
            "service_status": self.service_status,
            "environment": self.environment,
            "health_check_path": self.health_check_path,
            "has_github_token": self.has_github_token,
            "created_by": self.created_by,
            "owner_name": self.owner.name if self.owner else None,
            "instance_id": active.instance_id if active else None,
            "public_ip": active.public_ip if active else None,
            "app_url": active.app_url if active else None,
            "region": active.region if active else None,
            "health_status": health.health_status if health else "Unknown",
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


# 6.4 Deployments Table
class Deployment(db.Model):
    __tablename__ = "deployments"

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    template_id = db.Column(
        db.Integer, db.ForeignKey("deployment_templates.id", ondelete="SET NULL"), nullable=True
    )
    instance_id = db.Column(db.String(64), nullable=True, index=True)
    public_ip = db.Column(db.String(64), nullable=True)
    security_group_id = db.Column(db.String(64), nullable=True)
    region = db.Column(db.String(40), nullable=False, default="us-east-1")
    instance_type = db.Column(db.String(40), nullable=False, default="t3.micro")
    ami_id = db.Column(db.String(80), nullable=False, default="ami-ubuntu-2204-lts")
    storage_gb = db.Column(db.Integer, nullable=False, default=20)
    repository_branch = db.Column(db.String(120), nullable=False, default="main")
    commit_id = db.Column(db.String(64), nullable=True)
    app_url = db.Column(db.String(255), nullable=True)
    deployment_status = db.Column(db.String(40), nullable=False, default="Pending", index=True)
    progress_pct = db.Column(db.Integer, nullable=False, default=0)
    current_step = db.Column(db.String(120), nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    env_keys_snapshot = db.Column(db.Text, nullable=True)
    is_mock = db.Column(db.Boolean, nullable=False, default=True)
    deployed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    deployed_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    deployment_duration = db.Column(db.Integer, nullable=True)

    template = db.relationship("DeploymentTemplate", foreign_keys=[template_id])
    logs = db.relationship(
        "DeploymentLog",
        backref="deployment",
        lazy="dynamic",
        cascade="all, delete-orphan",
        order_by="DeploymentLog.created_at.asc(), DeploymentLog.id.asc()",
    )

    @property
    def env_keys(self) -> list[str]:
        try:
            return json.loads(self.env_keys_snapshot) if self.env_keys_snapshot else []
        except (ValueError, TypeError):
            return []

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "application_id": self.application_id,
            "app_name": self.application.app_name if self.application else None,
            "repository_url": self.application.repository_url if self.application else None,
            "template_id": self.template_id,
            "template_name": self.template.template_name if self.template else None,
            "instance_id": self.instance_id,
            "public_ip": self.public_ip,
            "security_group_id": self.security_group_id,
            "region": self.region,
            "instance_type": self.instance_type,
            "ami_id": self.ami_id,
            "storage_gb": self.storage_gb,
            "repository_branch": self.repository_branch,
            "commit_id": self.commit_id,
            "app_url": self.app_url,
            "deployment_status": self.deployment_status,
            "progress_pct": self.progress_pct,
            "current_step": self.current_step,
            "error_message": self.error_message,
            "env_keys": self.env_keys,
            "is_mock": self.is_mock,
            "deployed_by": self.deployed_by,
            "deployed_by_name": self.deployer.name if self.deployer else None,
            "deployed_at": self.deployed_at.isoformat() if self.deployed_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "deployment_duration": self.deployment_duration,
        }


# 6.5 Deployment Logs Table
class DeploymentLog(db.Model):
    __tablename__ = "deployment_logs"

    id = db.Column(db.Integer, primary_key=True)
    deployment_id = db.Column(
        db.Integer, db.ForeignKey("deployments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage = db.Column(db.String(64), nullable=True)
    log_level = db.Column(db.String(16), nullable=False, default="INFO", index=True)
    log_content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "deployment_id": self.deployment_id,
            "stage": self.stage,
            "log_level": self.log_level,
            "log_content": self.log_content,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.6 Environment Configurations Table
class EnvironmentConfiguration(db.Model):
    __tablename__ = "environment_configurations"
    __table_args__ = (
        db.UniqueConstraint("application_id", "variable_name", name="uq_app_env_var"),
    )

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    variable_name = db.Column(db.String(128), nullable=False)
    encrypted_value = db.Column(db.Text, nullable=False)
    is_sensitive = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self, decrypted_display: str = "••••••••") -> dict:
        return {
            "id": self.id,
            "application_id": self.application_id,
            "variable_name": self.variable_name,
            "display_value": decrypted_display,
            "is_sensitive": self.is_sensitive,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.7 Health Monitoring Table
class HealthMonitoring(db.Model):
    __tablename__ = "health_monitoring"

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    deployment_id = db.Column(
        db.Integer, db.ForeignKey("deployments.id", ondelete="SET NULL"), nullable=True
    )
    health_status = db.Column(db.String(24), nullable=False, default="Unknown")
    response_status = db.Column(db.Integer, nullable=True)
    response_time = db.Column(db.Float, nullable=True)
    error_detail = db.Column(db.String(255), nullable=True)
    checked_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "application_id": self.application_id,
            "deployment_id": self.deployment_id,
            "health_status": self.health_status,
            "response_status": self.response_status,
            "response_time": round(self.response_time, 2) if self.response_time is not None else None,
            "error_detail": self.error_detail,
            "checked_at": self.checked_at.isoformat() if self.checked_at else None,
        }


# 6.8 Notifications Table
class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="SET NULL"), nullable=True
    )
    deployment_id = db.Column(
        db.Integer, db.ForeignKey("deployments.id", ondelete="SET NULL"), nullable=True
    )
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    notification_type = db.Column(db.String(32), nullable=False, default="info")
    is_read = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "application_id": self.application_id,
            "deployment_id": self.deployment_id,
            "title": self.title,
            "message": self.message,
            "notification_type": self.notification_type,
            "is_read": self.is_read,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.9 Scheduled Tasks Table
class ScheduledTask(db.Model):
    __tablename__ = "scheduled_tasks"

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="CASCADE"), nullable=False
    )
    instance_id = db.Column(db.String(64), nullable=False)
    task_type = db.Column(db.String(16), nullable=False)  # start | stop
    scheduled_date = db.Column(db.Date, nullable=False, index=True)
    scheduled_time = db.Column(db.Time, nullable=False)
    recurrence = db.Column(db.String(16), nullable=False, default="once")  # once | daily | weekdays
    is_enabled = db.Column(db.Boolean, nullable=False, default=True)
    production_authorized = db.Column(db.Boolean, nullable=False, default=False)
    authorized_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    last_run_at = db.Column(db.DateTime, nullable=True)
    last_message = db.Column(db.String(255), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    creator = db.relationship("User", foreign_keys=[created_by])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "application_id": self.application_id,
            "app_name": self.application.app_name if self.application else None,
            "environment": self.application.environment if self.application else None,
            "instance_id": self.instance_id,
            "task_type": self.task_type,
            "scheduled_date": self.scheduled_date.isoformat() if self.scheduled_date else None,
            "scheduled_time": self.scheduled_time.strftime("%H:%M") if self.scheduled_time else None,
            "recurrence": self.recurrence,
            "is_enabled": self.is_enabled,
            "production_authorized": self.production_authorized,
            "status": self.status,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_message": self.last_message,
            "created_by_name": self.creator.name if self.creator else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.10 Resource Tracking Table
class ResourceTracking(db.Model):
    __tablename__ = "resource_tracking"

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deployment_id = db.Column(
        db.Integer, db.ForeignKey("deployments.id", ondelete="SET NULL"), nullable=True
    )
    resource_id = db.Column(db.String(80), nullable=False, index=True)
    resource_type = db.Column(db.String(40), nullable=False, index=True)  # EC2 Instance | Security Group
    resource_name = db.Column(db.String(160), nullable=True)
    region = db.Column(db.String(40), nullable=False)
    instance_type = db.Column(db.String(40), nullable=True)
    resource_status = db.Column(db.String(32), nullable=False, default="running", index=True)
    is_shared = db.Column(db.Boolean, nullable=False, default=False)
    is_platform_managed = db.Column(db.Boolean, nullable=False, default=True)
    is_mock = db.Column(db.Boolean, nullable=False, default=True)
    tags_json = db.Column(db.Text, nullable=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    terminated_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    owner = db.relationship("User", foreign_keys=[owner_id])

    @property
    def tags(self) -> dict:
        try:
            return json.loads(self.tags_json) if self.tags_json else {}
        except (ValueError, TypeError):
            return {}

    @property
    def is_unused(self) -> bool:
        if self.resource_status in ("terminated", "deleted"):
            return False
        if self.application_id is None:
            return True
        if self.resource_type == "EC2 Instance" and self.resource_status == "stopped":
            return True
        return False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "application_id": self.application_id,
            "app_name": self.application.app_name if self.application else "Unmapped",
            "deployment_id": self.deployment_id,
            "resource_id": self.resource_id,
            "resource_type": self.resource_type,
            "resource_name": self.resource_name,
            "region": self.region,
            "instance_type": self.instance_type,
            "resource_status": self.resource_status,
            "is_shared": self.is_shared,
            "is_platform_managed": self.is_platform_managed,
            "is_mock": self.is_mock,
            "is_unused": self.is_unused,
            "tags": self.tags,
            "owner_name": self.owner.name if self.owner else None,
            "terminated_at": self.terminated_at.isoformat() if self.terminated_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.11 Activity Logs Table
class ActivityLog(db.Model):
    __tablename__ = "activity_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    activity = db.Column(db.String(255), nullable=False)
    activity_type = db.Column(db.String(64), nullable=False, default="general", index=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="SET NULL"), nullable=True
    )
    activity_status = db.Column(db.String(24), nullable=False, default="SUCCESS")
    ip_address = db.Column(db.String(64), nullable=True)
    details_json = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    application = db.relationship("Application", foreign_keys=[application_id])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "user_name": self.user.name if self.user else "System",
            "user_email": self.user.email if self.user else None,
            "activity": self.activity,
            "activity_type": self.activity_type,
            "application_id": self.application_id,
            "app_name": self.application.app_name if self.application else None,
            "activity_status": self.activity_status,
            "ip_address": self.ip_address,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# 6.12 Rollback Records Table
class RollbackRecord(db.Model):
    __tablename__ = "rollback_records"

    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer, db.ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    previous_deployment_id = db.Column(
        db.Integer, db.ForeignKey("deployments.id", ondelete="CASCADE"), nullable=False
    )
    target_deployment_id = db.Column(
        db.Integer, db.ForeignKey("deployments.id", ondelete="CASCADE"), nullable=False
    )
    requested_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    rollback_status = db.Column(db.String(32), nullable=False, default="Rollback Pending")
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)

    requester = db.relationship("User", foreign_keys=[requested_by])
    previous_deployment = db.relationship("Deployment", foreign_keys=[previous_deployment_id])
    target_deployment = db.relationship("Deployment", foreign_keys=[target_deployment_id])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "application_id": self.application_id,
            "app_name": self.application.app_name if self.application else None,
            "previous_deployment_id": self.previous_deployment_id,
            "target_deployment_id": self.target_deployment_id,
            "requested_by_name": self.requester.name if self.requester else None,
            "rollback_status": self.rollback_status,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }


# Platform Settings Table (non-secret runtime defaults)
class PlatformSetting(db.Model):
    __tablename__ = "platform_settings"

    setting_key = db.Column(db.String(80), primary_key=True)
    setting_value = db.Column(db.String(255), nullable=False)
    description = db.Column(db.String(255), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    @classmethod
    def get_value(cls, key: str, default: str = "") -> str:
        row = db.session.get(cls, key)
        return row.setting_value if row else default

    @classmethod
    def set_value(cls, key: str, value: str, description: str | None = None) -> None:
        row = db.session.get(cls, key)
        if row:
            row.setting_value = str(value)
            if description is not None:
                row.description = description
        else:
            row = cls(setting_key=key, setting_value=str(value), description=description)
            db.session.add(row)
