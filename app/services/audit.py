"""Centralized audit logging and user notification helpers."""

from __future__ import annotations

import json
from flask import has_request_context, request
from flask_login import current_user

from app.extensions import db
from app.models import ActivityLog, Notification, User
from app.utils.security import sanitize_log_text


def log_activity(
    activity: str,
    activity_type: str = "general",
    user_id: int | None = None,
    application_id: int | None = None,
    status: str = "SUCCESS",
    details: dict | None = None,
) -> ActivityLog:
    """Persist an audit log record without leaking sensitive values."""
    resolved_user_id = user_id
    ip_addr = None
    if has_request_context():
        if resolved_user_id is None and current_user.is_authenticated:
            resolved_user_id = current_user.id
        ip_addr = request.headers.get("X-Forwarded-For", request.remote_addr or "")[:64]

    safe_activity = sanitize_log_text(activity)[:255]
    safe_details = None
    if details:
        safe_details = sanitize_log_text(json.dumps(details, default=str))

    record = ActivityLog(
        user_id=resolved_user_id,
        activity=safe_activity,
        activity_type=activity_type[:64],
        application_id=application_id,
        activity_status=status[:24],
        ip_address=ip_addr,
        details_json=safe_details,
    )
    db.session.add(record)
    db.session.commit()
    return record


def notify_user(
    user_id: int,
    title: str,
    message: str,
    notification_type: str = "info",
    application_id: int | None = None,
    deployment_id: int | None = None,
    also_admins: bool = False,
) -> list[Notification]:
    """Create one or more dashboard notifications."""
    target_ids = {user_id}
    if also_admins:
        admins = User.query.filter_by(role="admin", is_active=True).all()
        target_ids.update(admin.id for admin in admins)

    created = []
    safe_title = sanitize_log_text(title)[:160]
    safe_msg = sanitize_log_text(message)
    for uid in target_ids:
        note = Notification(
            user_id=uid,
            application_id=application_id,
            deployment_id=deployment_id,
            title=safe_title,
            message=safe_msg,
            notification_type=notification_type[:32],
            is_read=False,
        )
        db.session.add(note)
        created.append(note)
    db.session.commit()
    return created
