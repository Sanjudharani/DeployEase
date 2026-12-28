"""Application Health Monitoring service (SRS Module 13).

Performs HTTP health checks against deployed application URLs at a configurable
30-60 second interval and stores history in the health_monitoring table.
"""

from __future__ import annotations

import threading
import time
import requests

from app.extensions import db
from app.models import Application, Deployment, HealthMonitoring, PlatformSetting, utcnow
from app.services.audit import notify_user


def check_application_health(
    app_obj: Application,
    deployment: Deployment | None = None,
    allow_mock_probe: bool | None = None,
    timeout: int = 5,
) -> HealthMonitoring:
    """Run a single health check and persist the result."""
    dep = deployment or app_obj.active_deployment
    if not dep or not dep.app_url:
        record = HealthMonitoring(
            application_id=app_obj.id,
            deployment_id=dep.id if dep else None,
            health_status="Unknown",
            response_status=None,
            response_time=None,
            error_detail="Application is not deployed or has no active URL.",
            checked_at=utcnow(),
        )
        db.session.add(record)
        db.session.commit()
        return record

    if app_obj.service_status == "Stopped" or app_obj.status == "Stopped":
        record = HealthMonitoring(
            application_id=app_obj.id,
            deployment_id=dep.id,
            health_status="Unhealthy",
            response_status=503,
            response_time=0.0,
            error_detail="Application service is currently stopped.",
            checked_at=utcnow(),
        )
        db.session.add(record)
        db.session.commit()
        return record

    use_mock = dep.is_mock if allow_mock_probe is None else allow_mock_probe
    if use_mock:
        # Clearly simulated probe against RFC 5737 mock IP — never makes fake external requests
        latency = 42.0 + ((app_obj.id * 17 + dep.id * 13) % 65)
        is_up = app_obj.status == "Running" and app_obj.service_status == "Running"
        record = HealthMonitoring(
            application_id=app_obj.id,
            deployment_id=dep.id,
            health_status="Healthy" if is_up else "Unhealthy",
            response_status=200 if is_up else 503,
            response_time=latency if is_up else 0.0,
            error_detail=None if is_up else "Simulated service offline",
            checked_at=utcnow(),
        )
        db.session.add(record)
        db.session.commit()
        return record

    # Live HTTP health check for real deployed EC2 apps
    start = time.monotonic()
    prev_health = app_obj.latest_health
    try:
        resp = requests.get(dep.app_url, timeout=timeout, allow_redirects=True)
        elapsed_ms = (time.monotonic() - start) * 1000.0
        healthy = 200 <= resp.status_code < 400
        record = HealthMonitoring(
            application_id=app_obj.id,
            deployment_id=dep.id,
            health_status="Healthy" if healthy else "Unhealthy",
            response_status=resp.status_code,
            response_time=round(elapsed_ms, 2),
            error_detail=None if healthy else f"Unexpected HTTP {resp.status_code}",
            checked_at=utcnow(),
        )
    except requests.RequestException as exc:
        elapsed_ms = (time.monotonic() - start) * 1000.0
        record = HealthMonitoring(
            application_id=app_obj.id,
            deployment_id=dep.id,
            health_status="Unhealthy",
            response_status=None,
            response_time=round(elapsed_ms, 2),
            error_detail=str(exc)[:240],
            checked_at=utcnow(),
        )

    db.session.add(record)
    db.session.commit()

    if record.health_status == "Unhealthy" and (not prev_health or prev_health.health_status != "Unhealthy"):
        notify_user(
            user_id=app_obj.created_by,
            title=f"Health Check Alert: {app_obj.app_name}",
            message=f"{dep.app_url} reported Unhealthy ({record.error_detail or record.response_status}).",
            notification_type="warning",
            application_id=app_obj.id,
            deployment_id=dep.id,
            also_admins=True,
        )

    return record


def run_health_check_cycle(flask_app) -> int:
    with flask_app.app_context():
        timeout = int(flask_app.config.get("HEALTH_CHECK_TIMEOUT_SECONDS", 5))
        apps = Application.query.filter(Application.status.in_(["Running", "Stopped"])).all()
        for app_obj in apps:
            try:
                check_application_health(app_obj, timeout=timeout)
            except Exception:
                db.session.rollback()
        return len(apps)


_monitor_started = False
_monitor_lock = threading.Lock()


def start_health_monitor_thread(flask_app) -> None:
    global _monitor_started
    with _monitor_lock:
        if _monitor_started:
            return
        _monitor_started = True

    def _loop():
        while True:
            try:
                with flask_app.app_context():
                    interval_str = PlatformSetting.get_value(
                        "health_check_interval_seconds",
                        str(flask_app.config.get("HEALTH_CHECK_INTERVAL_SECONDS", 45)),
                    )
                    interval = max(30, min(300, int(interval_str or 45)))
                time.sleep(interval)
                run_health_check_cycle(flask_app)
            except Exception:
                time.sleep(30)

    threading.Thread(target=_loop, daemon=True, name="deployease-health-monitor").start()
