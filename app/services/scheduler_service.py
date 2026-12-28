"""Scheduled EC2 Server Management worker (SRS Module 16).

Executes scheduled EC2 start/stop operations with production shutdown authorization
checks, recurrence handling (once / daily / weekdays), and notifications.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import threading
import time

from app.aws.provider import get_aws_adapter
from app.extensions import db
from app.models import Application, ResourceTracking, ScheduledTask, utcnow
from app.services.audit import log_activity, notify_user


def execute_due_scheduled_tasks(flask_app, now: datetime | None = None) -> int:
    """Evaluate pending enabled tasks due at or before `now` and execute them."""
    executed_count = 0
    current = now or datetime.now()
    with flask_app.app_context():
        tasks = ScheduledTask.query.filter_by(is_enabled=True, status="pending").all()
        adapter = get_aws_adapter()
        for task in tasks:
            scheduled_dt = datetime.combine(task.scheduled_date, task.scheduled_time)
            if scheduled_dt > current:
                continue

            app_obj = db.session.get(Application, task.application_id)
            if not app_obj:
                task.status = "failed"
                task.last_message = "Associated application no longer exists."
                db.session.commit()
                continue

            # Production shutdown requires explicit authorization
            if task.task_type == "stop" and app_obj.environment == "production" and not task.production_authorized:
                task.status = "failed"
                task.last_run_at = utcnow()
                task.last_message = "Blocked: Production environment shutdown requires Administrator authorization."
                db.session.commit()
                notify_user(
                    user_id=task.created_by,
                    title=f"Scheduled Stop Blocked: {app_obj.app_name}",
                    message=task.last_message,
                    notification_type="warning",
                    application_id=app_obj.id,
                    also_admins=True,
                )
                continue

            resource = ResourceTracking.query.filter_by(
                resource_id=task.instance_id, resource_type="EC2 Instance"
            ).first()
            region = resource.region if resource else flask_app.config.get("AWS_DEFAULT_REGION", "us-east-1")

            try:
                if task.task_type == "start":
                    adapter.start_instance(task.instance_id, region)
                    new_res_status = "running"
                    app_obj.status = "Running"
                    app_obj.service_status = "Running"
                else:
                    adapter.stop_instance(task.instance_id, region)
                    new_res_status = "stopped"
                    app_obj.status = "Stopped"
                    app_obj.service_status = "Stopped"

                if resource:
                    resource.resource_status = new_res_status

                task.last_run_at = utcnow()
                task.last_message = f"EC2 {task.task_type} succeeded ({'MOCK AWS' if adapter.is_mock else 'LIVE AWS'})."

                if task.recurrence == "daily":
                    task.scheduled_date = task.scheduled_date + timedelta(days=1)
                    task.status = "pending"
                elif task.recurrence == "weekdays":
                    next_day = task.scheduled_date + timedelta(days=1)
                    while next_day.weekday() >= 5:
                        next_day += timedelta(days=1)
                    task.scheduled_date = next_day
                    task.status = "pending"
                else:
                    task.status = "executed"

                db.session.commit()
                executed_count += 1

                notify_user(
                    user_id=task.created_by,
                    title=f"Scheduled EC2 {task.task_type.title()}: {app_obj.app_name}",
                    message=f"Instance {task.instance_id} {task.task_type} completed.",
                    notification_type="info",
                    application_id=app_obj.id,
                )
                log_activity(
                    activity=f"Executed scheduled EC2 {task.task_type} for {app_obj.app_name} ({task.instance_id})",
                    activity_type="scheduled_ec2_operation",
                    user_id=task.created_by,
                    application_id=app_obj.id,
                    status="SUCCESS",
                )
            except Exception as exc:
                task.status = "failed"
                task.last_run_at = utcnow()
                task.last_message = str(exc)[:240]
                db.session.commit()

    return executed_count


_scheduler_started = False
_scheduler_lock = threading.Lock()


def start_scheduler_thread(flask_app) -> None:
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        _scheduler_started = True

    def _loop():
        while True:
            try:
                interval = max(15, int(flask_app.config.get("SCHEDULER_POLL_INTERVAL_SECONDS", 30)))
                time.sleep(interval)
                execute_due_scheduled_tasks(flask_app)
            except Exception:
                time.sleep(30)

    threading.Thread(target=_loop, daemon=True, name="deployease-scheduler").start()
