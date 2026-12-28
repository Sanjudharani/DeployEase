"""AWS Infrastructure Provider layer (EC2, Security Groups, IAM, Tagging).

Supports two explicit modes:
1. RealBoto3AWSAdapter — uses genuine Boto3 SDK calls with IAM credentials/roles
   from environment variables. Never hardcodes AWS keys.
2. MockAWSAdapter — explicitly labeled simulation adapter used ONLY when
   AWS_MOCK_MODE=true so developers can test and demonstrate DeployEase safely
   without provisioning billable AWS resources.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import hashlib
import secrets
from typing import Any

from flask import current_app

from app.utils.pricing import AWS_REGIONS, AMI_CATALOG, EC2_INSTANCE_TYPES
from app.utils.security import validate_ssh_cidr


def _build_tags(app_name: str, environment: str, owner_email: str, deployment_id: int | None) -> list[dict]:
    tags = [
        {"Key": "Project", "Value": "DeployEase"},
        {"Key": "ManagedBy", "Value": "DeployEase-Platform"},
        {"Key": "Application", "Value": app_name},
        {"Key": "Environment", "Value": environment},
        {"Key": "Owner", "Value": owner_email},
    ]
    if deployment_id is not None:
        tags.append({"Key": "DeploymentID", "Value": str(deployment_id)})
    return tags


class BaseAWSAdapter(ABC):
    is_mock: bool = True

    @abstractmethod
    def test_connection(self, region: str) -> dict[str, Any]:
        pass

    @abstractmethod
    def create_security_group(
        self,
        group_name: str,
        description: str,
        region: str,
        app_port: int,
        allowed_ssh_cidr: str,
        tags: list[dict],
    ) -> dict[str, Any]:
        pass

    @abstractmethod
    def launch_ec2_instance(
        self,
        app_name: str,
        region: str,
        instance_type: str,
        ami_id: str,
        storage_gb: int,
        security_group_id: str,
        user_data: str,
        tags: list[dict],
    ) -> dict[str, Any]:
        pass

    @abstractmethod
    def start_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        pass

    @abstractmethod
    def stop_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        pass

    @abstractmethod
    def reboot_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        pass

    @abstractmethod
    def terminate_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        pass

    @abstractmethod
    def delete_security_group(self, group_id: str, region: str) -> dict[str, Any]:
        pass

    @abstractmethod
    def check_iam_permissions(self, region: str) -> dict[str, Any]:
        pass


class MockAWSAdapter(BaseAWSAdapter):
    """Explicitly labeled mock AWS adapter for local dev/demo/pytest.

    Creates ZERO real AWS resources and clearly marks all results with is_mock=True.
    """

    is_mock = True

    def test_connection(self, region: str) -> dict[str, Any]:
        return {
            "connected": True,
            "is_mock": True,
            "mode_label": "MOCK AWS MODE (Simulated)",
            "region": region,
            "account_id": "000000000000",
            "identity_arn": "arn:aws:iam::000000000000:role/DeployEaseMockRole",
            "message": (
                "Operating in explicit Mock AWS Mode. No real AWS API calls are made "
                "and no billable resources are created. Set AWS_MOCK_MODE=false in .env "
                "with valid IAM credentials to connect to live AWS."
            ),
        }

    def check_iam_permissions(self, region: str) -> dict[str, Any]:
        return {
            "ok": True,
            "is_mock": True,
            "permissions": {
                "ec2:RunInstances": True,
                "ec2:DescribeInstances": True,
                "ec2:StartInstances": True,
                "ec2:StopInstances": True,
                "ec2:TerminateInstances": True,
                "ec2:CreateSecurityGroup": True,
                "ec2:AuthorizeSecurityGroupIngress": True,
                "ec2:DeleteSecurityGroup": True,
                "ec2:CreateTags": True,
            },
            "message": "Simulated IAM least-privilege check passed (Mock AWS Mode).",
        }

    def create_security_group(
        self,
        group_name: str,
        description: str,
        region: str,
        app_port: int,
        allowed_ssh_cidr: str,
        tags: list[dict],
    ) -> dict[str, Any]:
        ok, cidr_msg = validate_ssh_cidr(allowed_ssh_cidr)
        if not ok:
            raise ValueError(cidr_msg)
        sg_hash = hashlib.md5(f"{group_name}:{region}:{secrets.token_hex(4)}".encode()).hexdigest()[:17]
        sg_id = f"sg-mock{sg_hash[:12]}"
        ingress_rules = [
            {"port": 22, "protocol": "tcp", "cidr": allowed_ssh_cidr, "description": "Restricted SSH"},
            {"port": 80, "protocol": "tcp", "cidr": "0.0.0.0/0", "description": "HTTP Web Traffic"},
            {"port": 443, "protocol": "tcp", "cidr": "0.0.0.0/0", "description": "HTTPS Web Traffic"},
        ]
        if app_port not in (22, 80, 443):
            ingress_rules.append(
                {"port": app_port, "protocol": "tcp", "cidr": "0.0.0.0/0", "description": "Application Port"}
            )
        return {
            "security_group_id": sg_id,
            "group_name": group_name,
            "region": region,
            "ingress_rules": ingress_rules,
            "tags": tags,
            "is_mock": True,
        }

    def launch_ec2_instance(
        self,
        app_name: str,
        region: str,
        instance_type: str,
        ami_id: str,
        storage_gb: int,
        security_group_id: str,
        user_data: str,
        tags: list[dict],
    ) -> dict[str, Any]:
        tok = secrets.token_hex(8)
        instance_id = f"i-mock{tok[:13]}"
        oct1 = 203
        oct2 = 0
        oct3 = 113  # RFC 5737 TEST-NET-3 documentation IP range
        oct4 = (int(tok[:2], 16) % 240) + 10
        public_ip = f"{oct1}.{oct2}.{oct3}.{oct4}"
        return {
            "instance_id": instance_id,
            "public_ip": public_ip,
            "region": region,
            "instance_type": instance_type,
            "ami_id": ami_id,
            "storage_gb": storage_gb,
            "security_group_id": security_group_id,
            "status": "running",
            "tags": tags,
            "user_data_bytes": len(user_data.encode("utf-8")),
            "is_mock": True,
        }

    def start_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        return {"instance_id": instance_id, "region": region, "status": "running", "is_mock": True}

    def stop_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        return {"instance_id": instance_id, "region": region, "status": "stopped", "is_mock": True}

    def reboot_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        return {"instance_id": instance_id, "region": region, "status": "running", "is_mock": True}

    def terminate_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        return {"instance_id": instance_id, "region": region, "status": "terminated", "is_mock": True}

    def delete_security_group(self, group_id: str, region: str) -> dict[str, Any]:
        return {"security_group_id": group_id, "region": region, "deleted": True, "is_mock": True}


class RealBoto3AWSAdapter(BaseAWSAdapter):
    """Genuine Boto3 AWS adapter. Reads credentials strictly from env or IAM role."""

    is_mock = False

    def _session(self, region: str):
        import boto3

        kwargs: dict[str, Any] = {"region_name": region}
        access_key = current_app.config.get("AWS_ACCESS_KEY_ID") or ""
        secret_key = current_app.config.get("AWS_SECRET_ACCESS_KEY") or ""
        session_token = current_app.config.get("AWS_SESSION_TOKEN") or ""
        if access_key and secret_key:
            kwargs["aws_access_key_id"] = access_key
            kwargs["aws_secret_access_key"] = secret_key
            if session_token:
                kwargs["aws_session_token"] = session_token
        return boto3.Session(**kwargs)

    def test_connection(self, region: str) -> dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

        try:
            session = self._session(region)
            sts = session.client("sts")
            ident = sts.get_caller_identity()
            return {
                "connected": True,
                "is_mock": False,
                "mode_label": "LIVE AWS CONNECTED",
                "region": region,
                "account_id": ident.get("Account"),
                "identity_arn": ident.get("Arn"),
                "message": "Successfully authenticated with AWS STS.",
            }
        except NoCredentialsError:
            return {
                "connected": False,
                "is_mock": False,
                "mode_label": "LIVE AWS (No Credentials)",
                "region": region,
                "account_id": None,
                "identity_arn": None,
                "message": "No AWS credentials found. Configure AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or attach an IAM role.",
            }
        except (ClientError, BotoCoreError) as exc:
            return {
                "connected": False,
                "is_mock": False,
                "mode_label": "LIVE AWS (Connection Failed)",
                "region": region,
                "account_id": None,
                "identity_arn": None,
                "message": f"AWS connection error: {str(exc)}",
            }

    def check_iam_permissions(self, region: str) -> dict[str, Any]:
        conn = self.test_connection(region)
        if not conn["connected"]:
            return {"ok": False, "is_mock": False, "permissions": {}, "message": conn["message"]}
        try:
            ec2 = self._session(region).client("ec2")
            ec2.describe_instances(MaxResults=5)
            ec2.describe_security_groups(MaxResults=5)
            return {
                "ok": True,
                "is_mock": False,
                "permissions": {
                    "ec2:DescribeInstances": True,
                    "ec2:DescribeSecurityGroups": True,
                },
                "message": "AWS EC2 read permissions verified.",
            }
        except Exception as exc:
            return {
                "ok": False,
                "is_mock": False,
                "permissions": {},
                "message": f"IAM permission verification failed: {str(exc)}",
            }

    def _resolve_ami_id(self, ec2_client, ami_choice: str) -> str:
        """Resolve friendly catalog alias to latest official SSM/EC2 AMI ID."""
        if ami_choice.startswith("ami-") and len(ami_choice) == 21 and "mock" not in ami_choice:
            return ami_choice
        filters = [
            {"Name": "name", "Values": ["ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*"]},
            {"Name": "state", "Values": ["available"]},
        ]
        owners = ["099720109477"]  # Canonical
        if "2404" in ami_choice:
            filters[0]["Values"] = ["ubuntu/images/hvm-ssd-noble-24.04-amd64-server-*"]
        elif "al2023" in ami_choice:
            filters[0]["Values"] = ["al2023-ami-2023*-x86_64"]
            owners = ["137112412989"]  # Amazon

        resp = ec2_client.describe_images(Owners=owners, Filters=filters)
        images = sorted(resp.get("Images", []), key=lambda x: x.get("CreationDate", ""), reverse=True)
        if not images:
            raise RuntimeError(f"No matching AMI found for '{ami_choice}'.")
        return images[0]["ImageId"]

    def create_security_group(
        self,
        group_name: str,
        description: str,
        region: str,
        app_port: int,
        allowed_ssh_cidr: str,
        tags: list[dict],
    ) -> dict[str, Any]:
        ok, cidr_msg = validate_ssh_cidr(allowed_ssh_cidr)
        if not ok:
            raise ValueError(cidr_msg)

        ec2 = self._session(region).client("ec2")
        vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"]
        if not vpcs:
            raise RuntimeError(f"No default VPC found in region {region}.")
        vpc_id = vpcs[0]["VpcId"]

        sg = ec2.create_security_group(
            GroupName=group_name,
            Description=description[:250],
            VpcId=vpc_id,
            TagSpecifications=[{"ResourceType": "security-group", "Tags": tags}],
        )
        sg_id = sg["GroupId"]

        permissions = [
            {
                "IpProtocol": "tcp",
                "FromPort": 22,
                "ToPort": 22,
                "IpRanges": [{"CidrIp": allowed_ssh_cidr, "Description": "Authorized SSH"}],
            },
            {
                "IpProtocol": "tcp",
                "FromPort": 80,
                "ToPort": 80,
                "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "HTTP"}],
            },
            {
                "IpProtocol": "tcp",
                "FromPort": 443,
                "ToPort": 443,
                "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "HTTPS"}],
            },
        ]
        if app_port not in (22, 80, 443):
            permissions.append(
                {
                    "IpProtocol": "tcp",
                    "FromPort": app_port,
                    "ToPort": app_port,
                    "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "App Port"}],
                }
            )
        ec2.authorize_security_group_ingress(GroupId=sg_id, IpPermissions=permissions)
        return {
            "security_group_id": sg_id,
            "group_name": group_name,
            "region": region,
            "ingress_rules": permissions,
            "tags": tags,
            "is_mock": False,
        }

    def launch_ec2_instance(
        self,
        app_name: str,
        region: str,
        instance_type: str,
        ami_id: str,
        storage_gb: int,
        security_group_id: str,
        user_data: str,
        tags: list[dict],
    ) -> dict[str, Any]:
        ec2 = self._session(region).client("ec2")
        resolved_ami = self._resolve_ami_id(ec2, ami_id)
        instance_tags = tags + [{"Key": "Name", "Value": f"deployease-{app_name}"}]
        resp = ec2.run_instances(
            ImageId=resolved_ami,
            InstanceType=instance_type,
            MinCount=1,
            MaxCount=1,
            SecurityGroupIds=[security_group_id],
            UserData=user_data,
            BlockDeviceMappings=[
                {
                    "DeviceName": "/dev/sda1",
                    "Ebs": {
                        "VolumeSize": int(storage_gb),
                        "VolumeType": "gp3",
                        "DeleteOnTermination": True,
                        "Encrypted": True,
                    },
                }
            ],
            MetadataOptions={"HttpTokens": "required"},  # Enforce IMDSv2
            TagSpecifications=[{"ResourceType": "instance", "Tags": instance_tags}],
        )
        instance = resp["Instances"][0]
        instance_id = instance["InstanceId"]

        waiter = ec2.get_waiter("instance_running")
        waiter.wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 36})

        desc = ec2.describe_instances(InstanceIds=[instance_id])
        live = desc["Reservations"][0]["Instances"][0]
        return {
            "instance_id": instance_id,
            "public_ip": live.get("PublicIpAddress"),
            "region": region,
            "instance_type": instance_type,
            "ami_id": resolved_ami,
            "storage_gb": storage_gb,
            "security_group_id": security_group_id,
            "status": live.get("State", {}).get("Name", "running"),
            "tags": instance_tags,
            "is_mock": False,
        }

    def start_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        ec2 = self._session(region).client("ec2")
        ec2.start_instances(InstanceIds=[instance_id])
        return {"instance_id": instance_id, "region": region, "status": "running", "is_mock": False}

    def stop_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        ec2 = self._session(region).client("ec2")
        ec2.stop_instances(InstanceIds=[instance_id])
        return {"instance_id": instance_id, "region": region, "status": "stopped", "is_mock": False}

    def reboot_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        ec2 = self._session(region).client("ec2")
        ec2.reboot_instances(InstanceIds=[instance_id])
        return {"instance_id": instance_id, "region": region, "status": "running", "is_mock": False}

    def terminate_instance(self, instance_id: str, region: str) -> dict[str, Any]:
        ec2 = self._session(region).client("ec2")
        ec2.terminate_instances(InstanceIds=[instance_id])
        return {"instance_id": instance_id, "region": region, "status": "terminated", "is_mock": False}

    def delete_security_group(self, group_id: str, region: str) -> dict[str, Any]:
        ec2 = self._session(region).client("ec2")
        ec2.delete_security_group(GroupId=group_id)
        return {"security_group_id": group_id, "region": region, "deleted": True, "is_mock": False}


def get_aws_adapter() -> BaseAWSAdapter:
    """Return the configured AWS adapter based on AWS_MOCK_MODE env/setting."""
    from app.models import PlatformSetting

    setting = PlatformSetting.get_value("aws_mock_mode", "")
    if setting:
        use_mock = setting.lower() in {"true", "1", "yes"}
    else:
        use_mock = bool(current_app.config.get("AWS_MOCK_MODE", True))

    return MockAWSAdapter() if use_mock else RealBoto3AWSAdapter()


def build_resource_tags(app_name: str, environment: str, owner_email: str, deployment_id: int | None = None) -> list[dict]:
    return _build_tags(app_name, environment, owner_email, deployment_id)


def get_aws_catalog() -> dict[str, Any]:
    return {
        "regions": AWS_REGIONS,
        "instance_types": EC2_INSTANCE_TYPES,
        "amis": AMI_CATALOG,
    }
