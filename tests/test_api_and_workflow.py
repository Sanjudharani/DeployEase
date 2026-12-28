"""End-to-end API, deployment workflow, monitoring, rollback, cost, and destruction tests."""

from datetime import date, datetime, timedelta
from unittest.mock import patch

from app.extensions import db
from app.models import DeploymentTemplate, ResourceTracking, ScheduledTask
from app.services.scheduler_service import execute_due_scheduled_tasks
from tests.conftest import login_as


def _mock_inspect_ok(self, repo_url, branch="main"):
    return {
        "valid": True,
        "accessible": True,
        "status": "passed",
        "message": "Repository accessible.",
        "owner": "acme",
        "repo": "sample-flask",
        "default_branch": "main",
        "branches": ["main", "develop"],
        "branch_exists": True,
        "commit_id": "abc123def456",
        "files": ["app.py", "requirements.txt"],
        "is_private": False,
        "offline": False,
    }


def test_predefined_templates_seeded(app, client, admin_user):
    login_as(client, admin_user.email, "AdminPass123")
    res = client.get("/api/templates")
    assert res.status_code == 200
    types = {t["application_type"] for t in res.get_json()["templates"]}
    assert types == {"PHP", "Laravel", "Python Flask", "Node.js", "WordPress"}


def test_developer_cannot_modify_templates(client, dev_user):
    login_as(client, dev_user.email, "DevPass123")
    tpl_res = client.post(
        "/api/templates",
        json={"template_name": "Evil Custom", "application_type": "PHP", "script_content": "echo hi"},
    )
    assert tpl_res.status_code == 403


def test_full_application_deployment_rollback_and_destroy_lifecycle(app, client, admin_user):
    login_as(client, admin_user.email, "AdminPass123")

    # 1. Register Application
    app_res = client.post(
        "/api/applications",
        json={
            "app_name": "acme-flask-api",
            "description": "Production Flask REST API",
            "repository_url": "https://github.com/acme/sample-flask",
            "branch_name": "main",
            "deployment_type": "Python Flask",
            "application_port": 5000,
            "environment": "production",
            "github_token": "ghp_SuperSecretTokenValue1234567890",
        },
    )
    assert app_res.status_code == 201
    app_data = app_res.get_json()["application"]
    app_id = app_data["id"]
    assert app_data["has_github_token"] is True
    assert "ghp_" not in str(app_data)

    # 2. Add Sensitive Env Variable and confirm it is masked
    env_res = client.post(
        f"/api/applications/{app_id}/env",
        json={"variable_name": "DATABASE_PASSWORD", "value": "SuperSecretDB!99", "is_sensitive": True},
    )
    assert env_res.status_code == 201
    assert "SuperSecretDB!99" not in env_res.get_json()["env_var"]["display_value"]

    # 3. Pre-deployment validation blocks open SSH 0.0.0.0/0
    with patch("app.services.github_service.GitHubService.inspect_repository", _mock_inspect_ok):
        bad_val = client.post(
            "/api/validate",
            json={"application_id": app_id, "region": "us-east-1", "instance_type": "t3.micro", "allowed_ssh_cidr": "0.0.0.0/0"},
        )
        assert bad_val.status_code == 200
        assert bad_val.get_json()["overall_status"] == "Validation Failed"
        assert bad_val.get_json()["can_deploy"] is False

        # Valid CIDR passes validation
        good_val = client.post(
            "/api/validate",
            json={"application_id": app_id, "region": "us-east-1", "instance_type": "t3.micro", "allowed_ssh_cidr": "203.0.113.10/32"},
        )
        assert good_val.status_code == 200
        assert good_val.get_json()["overall_status"] == "Validation Passed"

        # 4. Trigger Deployment #1 (runs synchronously in testing mode)
        dep1_res = client.post(
            "/api/deployments",
            json={
                "application_id": app_id,
                "region": "us-east-1",
                "instance_type": "t3.micro",
                "storage_gb": 20,
                "branch": "main",
                "allowed_ssh_cidr": "203.0.113.10/32",
            },
        )
        assert dep1_res.status_code == 202
        dep1 = dep1_res.get_json()["deployment"]
        assert dep1["deployment_status"] == "Running"
        assert dep1["is_mock"] is True
        assert dep1["instance_id"].startswith("i-mock")

        # Logs must NEVER leak secret values
        logs_res = client.get(f"/api/deployments/{dep1['id']}/logs")
        logs_text = str(logs_res.get_json()["logs"])
        assert "SuperSecretDB!99" not in logs_text
        assert "ghp_SuperSecretTokenValue1234567890" not in logs_text

        # 5. Trigger Deployment #2 & Compare
        dep2_res = client.post(
            "/api/deployments",
            json={
                "application_id": app_id,
                "region": "us-east-1",
                "instance_type": "t3.small",
                "storage_gb": 30,
                "branch": "develop",
                "allowed_ssh_cidr": "203.0.113.10/32",
            },
        )
        assert dep2_res.status_code == 202
        dep2 = dep2_res.get_json()["deployment"]
        cmp_res = client.get(f"/api/deployments/compare?a={dep1['id']}&b={dep2['id']}")
        assert cmp_res.status_code == 200
        assert len(cmp_res.get_json()["differences"]) >= 8

        # 6. One-Click Rollback back to Deployment #1
        rb_res = client.post(f"/api/deployments/{dep1['id']}/rollback")
        assert rb_res.status_code == 202
        assert rb_res.get_json()["rollback"]["rollback_status"] == "Rollback Successful"

    # 7. Separated App Service Stop must NOT stop EC2 instance
    svc_res = client.post(f"/api/applications/{app_id}/service/stop")
    assert svc_res.status_code == 200
    assert svc_res.get_json()["application"]["service_status"] == "Stopped"
    ec2_res = ResourceTracking.query.filter_by(resource_id=dep1["instance_id"]).first()
    assert ec2_res.resource_status == "running"

    # 8. Dashboard & Cost Estimation reflect real DB rows
    dash = client.get("/api/dashboard/summary?range=30d").get_json()
    assert dash["kpis"]["total_applications"] == 1
    assert dash["kpis"]["total_deployments"] == 2
    assert dash["kpis"]["running_ec2"] >= 1

    costs = client.get("/api/costs").get_json()
    assert costs["summary"]["total_monthly_usd"] > 0
    assert "NOT actual AWS billing" in costs["disclaimer"]

    # 9. Scheduled Task production shutdown guard
    sch_res = client.post(
        "/api/schedules",
        json={
            "application_id": app_id,
            "instance_id": dep1["instance_id"],
            "task_type": "stop",
            "scheduled_date": date.today().isoformat(),
            "scheduled_time": "00:00",
            "recurrence": "once",
        },
    )
    assert sch_res.status_code == 201
    assert execute_due_scheduled_tasks(app, now=datetime.now() + timedelta(minutes=5)) == 1

    # 10. Environment destruction requires explicit confirmation and skips shared resources
    shared_sg = ResourceTracking(
        application_id=app_id,
        resource_id="sg-shared-db",
        resource_type="Security Group",
        region="us-east-1",
        resource_status="active",
        is_shared=True,
        is_platform_managed=False,
        is_mock=True,
        owner_id=admin_user.id,
    )
    db.session.add(shared_sg)
    db.session.commit()

    # Reject wrong confirmation phrase
    assert client.post(f"/api/applications/{app_id}/destroy", json={"confirm_name": "wrong"}).status_code == 400

    dest_res = client.post(f"/api/applications/{app_id}/destroy", json={"confirm_name": "acme-flask-api"})
    assert dest_res.status_code == 200
    dest = dest_res.get_json()
    assert dep1["instance_id"] in dest["terminated_resources"]
    assert "sg-shared-db" in dest["skipped_shared_resources"]

    # Activity logs captured audit trail
    act_res = client.get("/api/admin/activity")
    assert act_res.status_code == 200
    assert len(act_res.get_json()["activities"]) >= 5
