"""Pre-Deployment Validation service (SRS Module 6).

Validates GitHub repository URL, accessibility, branch, required files,
application port, deployment template, environment variables, SSH CIDR,
AWS connectivity, and IAM permissions before provisioning EC2.
"""

from __future__ import annotations

from flask import current_app

from app.aws.provider import get_aws_adapter
from app.models import Application, DeploymentTemplate, PlatformSetting
from app.services.github_service import GitHubService
from app.utils.pricing import AWS_REGIONS, EC2_INSTANCE_TYPES, REQUIRED_FILES_BY_TYPE
from app.utils.security import decrypt_value, validate_port, validate_ssh_cidr


def run_pre_deployment_validation(
    app_obj: Application,
    template: DeploymentTemplate | None = None,
    region: str | None = None,
    instance_type: str | None = None,
    allowed_ssh_cidr: str | None = None,
    branch: str | None = None,
) -> dict:
    """Execute mandatory and advisory pre-deployment checks.

    Returns a structured report with overall_status in:
      - 'Validation Passed'
      - 'Validation Warning'
      - 'Validation Failed'
    """
    checks: list[dict] = []
    target_template = template or app_obj.template
    target_branch = (branch or app_obj.branch_name or "main").strip()
    target_region = (region or current_app.config.get("AWS_DEFAULT_REGION", "us-east-1")).strip()
    target_instance_type = (instance_type or "t3.micro").strip()
    ssh_cidr = (
        allowed_ssh_cidr
        or PlatformSetting.get_value("allowed_ssh_cidr", "")
        or current_app.config.get("ALLOWED_SSH_CIDR", "203.0.113.10/32")
    )

    def add_check(name: str, status: str, message: str, suggestion: str = "", mandatory: bool = True):
        checks.append(
            {
                "name": name,
                "status": status,  # passed | warning | failed
                "message": message,
                "suggestion": suggestion,
                "mandatory": mandatory,
            }
        )

    # 1. GitHub Repository URL & Accessibility & Branch
    token = decrypt_value(app_obj.github_token_encrypted) if app_obj.github_token_encrypted else ""
    if not token:
        token = current_app.config.get("GITHUB_DEFAULT_TOKEN", "")
    gh = GitHubService(token=token)
    repo_info = gh.inspect_repository(app_obj.repository_url, target_branch)

    if not repo_info["valid"]:
        add_check(
            "GitHub Repository URL",
            "failed",
            repo_info["message"],
            "Use a valid HTTPS URL such as https://github.com/organization/repository.",
            mandatory=True,
        )
    else:
        add_check(
            "GitHub Repository URL",
            "passed",
            f"Valid GitHub URL ({repo_info['owner']}/{repo_info['repo']}).",
            mandatory=True,
        )

    if repo_info["valid"]:
        if repo_info.get("offline"):
            add_check(
                "Repository Accessibility & Branch",
                "warning",
                repo_info["message"],
                "Ensure outbound internet access to github.com before deploying to live AWS.",
                mandatory=False,
            )
        elif repo_info.get("accessible"):
            add_check(
                "Repository Accessibility & Branch",
                "passed",
                f"Branch '{target_branch}' is accessible"
                + (f" (HEAD {repo_info['commit_id']})." if repo_info.get("commit_id") else "."),
                mandatory=True,
            )
        else:
            add_check(
                "Repository Accessibility & Branch",
                repo_info["status"] if repo_info["status"] in ("warning", "failed") else "failed",
                repo_info["message"],
                "Verify the repository exists, the branch name is correct, and configure a GitHub token for private repos.",
                mandatory=True if repo_info["status"] == "failed" else False,
            )

    # 2. Required application files
    expected_files = (
        target_template.required_files
        if target_template and target_template.required_files
        else REQUIRED_FILES_BY_TYPE.get(app_obj.deployment_type, [])
    )
    if expected_files:
        if repo_info.get("files"):
            present = [f for f in expected_files if f in repo_info["files"]]
            missing = [f for f in expected_files if f not in repo_info["files"]]
            if not missing:
                add_check(
                    "Required Application Files",
                    "passed",
                    f"Detected required files: {', '.join(present)}.",
                    mandatory=False,
                )
            else:
                add_check(
                    "Required Application Files",
                    "warning",
                    f"Missing expected root files for {app_obj.deployment_type}: {', '.join(missing)}.",
                    "Confirm these files exist in the repository root or adjust the custom template script.",
                    mandatory=False,
                )
        else:
            add_check(
                "Required Application Files",
                "warning",
                f"Could not inspect repository files remotely. Expected: {', '.join(expected_files)}.",
                "Verify these entry-point/dependency files exist in your selected branch.",
                mandatory=False,
            )

    # 3. Deployment Template check
    if not target_template:
        add_check(
            "Deployment Template",
            "failed",
            "No deployment template selected.",
            "Select an active deployment template matching your application type.",
            mandatory=True,
        )
    elif target_template.status != "active":
        add_check(
            "Deployment Template",
            "failed",
            f"Template '{target_template.template_name}' is currently disabled.",
            "Choose an active template or ask an Administrator to enable this template.",
            mandatory=True,
        )
    else:
        add_check(
            "Deployment Template",
            "passed",
            f"Using '{target_template.template_name}' v{target_template.version} ({target_template.application_type}).",
            mandatory=True,
        )

    # 4. Application port validation
    port_ok, port_num, port_msg = validate_port(app_obj.application_port)
    if not port_ok:
        add_check(
            "Application Port",
            "failed",
            port_msg,
            "Set a valid TCP port between 1 and 65535 (e.g., 80, 3000, 5000).",
            mandatory=True,
        )
    else:
        add_check("Application Port", "passed", f"Configured TCP port {port_num}.", mandatory=True)

    # 5. Environment variables check
    env_count = app_obj.env_vars.count()
    if app_obj.deployment_type == "WordPress":
        keys = {e.variable_name for e in app_obj.env_vars.all()}
        required_wp = {"DATABASE_HOST", "DATABASE_NAME", "DATABASE_USER", "DATABASE_PASSWORD"}
        missing_wp = sorted(required_wp - keys)
        if missing_wp:
            add_check(
                "Environment Variables",
                "warning",
                f"WordPress recommends database env vars: {', '.join(missing_wp)}.",
                "Add database credentials in the Environment Variables tab before live deployment.",
                mandatory=False,
            )
        else:
            add_check(
                "Environment Variables",
                "passed",
                f"{env_count} encrypted environment variables configured (including WordPress DB settings).",
                mandatory=False,
            )
    elif env_count > 0:
        add_check(
            "Environment Variables",
            "passed",
            f"{env_count} environment variable(s) configured and encrypted at rest.",
            mandatory=False,
        )
    else:
        add_check(
            "Environment Variables",
            "warning",
            "No environment variables configured yet.",
            "Add APP_ENV, APP_PORT, or database variables if required by your application.",
            mandatory=False,
        )

    # 6. Region & Instance Type check
    valid_regions = {r["code"] for r in AWS_REGIONS}
    valid_instances = {i["type"] for i in EC2_INSTANCE_TYPES}
    if target_region not in valid_regions:
        add_check(
            "AWS Region",
            "failed",
            f"Unsupported region '{target_region}'.",
            f"Select one of: {', '.join(sorted(valid_regions))}.",
            mandatory=True,
        )
    else:
        add_check("AWS Region", "passed", f"Target AWS region '{target_region}' is valid.", mandatory=True)

    if target_instance_type not in valid_instances:
        add_check(
            "EC2 Instance Type",
            "warning",
            f"Instance type '{target_instance_type}' is not in the standard cost catalog.",
            "Pricing estimates will fall back to the default t3.small hourly rate.",
            mandatory=False,
        )
    else:
        add_check("EC2 Instance Type", "passed", f"Selected EC2 type: {target_instance_type}.", mandatory=True)

    # 7. SSH Security CIDR check
    cidr_ok, cidr_msg = validate_ssh_cidr(ssh_cidr)
    if not cidr_ok:
        add_check(
            "SSH Access Restriction",
            "failed",
            cidr_msg,
            "Restrict SSH port 22 to a specific IP or VPN subnet (e.g., 203.0.113.10/32).",
            mandatory=True,
        )
    else:
        add_check("SSH Access Restriction", "passed", cidr_msg, mandatory=True)

    # 8. AWS Connectivity & IAM Permissions
    adapter = get_aws_adapter()
    conn = adapter.test_connection(target_region)
    if conn["connected"]:
        add_check(
            "AWS Connectivity",
            "passed",
            f"{conn['mode_label']}: {conn['message']}",
            mandatory=True,
        )
    else:
        add_check(
            "AWS Connectivity",
            "failed",
            conn["message"],
            "Verify AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or switch AWS_MOCK_MODE=true for local simulation.",
            mandatory=True,
        )

    iam = adapter.check_iam_permissions(target_region)
    if iam["ok"]:
        add_check("IAM Permissions", "passed", iam["message"], mandatory=True)
    else:
        add_check(
            "IAM Permissions",
            "failed",
            iam["message"],
            "Attach the least-privilege DeployEase IAM policy described in README.md.",
            mandatory=True,
        )

    has_mandatory_failure = any(c["status"] == "failed" and c["mandatory"] for c in checks)
    has_warning = any(c["status"] == "warning" for c in checks)

    if has_mandatory_failure:
        overall = "Validation Failed"
        can_deploy = False
    elif has_warning:
        overall = "Validation Warning"
        can_deploy = True
    else:
        overall = "Validation Passed"
        can_deploy = True

    return {
        "overall_status": overall,
        "can_deploy": can_deploy,
        "is_mock_aws": adapter.is_mock,
        "commit_id": repo_info.get("commit_id"),
        "checks": checks,
        "summary": {
            "passed": sum(1 for c in checks if c["status"] == "passed"),
            "warning": sum(1 for c in checks if c["status"] == "warning"),
            "failed": sum(1 for c in checks if c["status"] == "failed"),
        },
    }
