"""AWS reference catalog: regions, EC2 instance types, AMIs, and cost estimation rates.

NOTE: Hourly rates are approximate on-demand reference prices used for DeployEase
cost estimation only (Estimated Cost = Hourly Instance Rate * Running Hours).
They are NOT actual AWS billing amounts and exclude EBS storage, data transfer, and taxes.
"""

from __future__ import annotations

AWS_REGIONS = [
    {"code": "us-east-1", "name": "US East (N. Virginia)", "multiplier": 1.00},
    {"code": "us-east-2", "name": "US East (Ohio)", "multiplier": 1.00},
    {"code": "us-west-2", "name": "US West (Oregon)", "multiplier": 1.00},
    {"code": "eu-west-1", "name": "Europe (Ireland)", "multiplier": 1.08},
    {"code": "eu-central-1", "name": "Europe (Frankfurt)", "multiplier": 1.12},
    {"code": "ap-south-1", "name": "Asia Pacific (Mumbai)", "multiplier": 0.96},
    {"code": "ap-southeast-1", "name": "Asia Pacific (Singapore)", "multiplier": 1.14},
    {"code": "ap-northeast-1", "name": "Asia Pacific (Tokyo)", "multiplier": 1.18},
]

REGION_MULTIPLIER = {r["code"]: r["multiplier"] for r in AWS_REGIONS}

EC2_INSTANCE_TYPES = [
    {"type": "t2.micro", "vcpu": 1, "memory_gb": 1.0, "base_hourly_usd": 0.0116, "tier": "Free Tier Eligible"},
    {"type": "t3.micro", "vcpu": 2, "memory_gb": 1.0, "base_hourly_usd": 0.0104, "tier": "General Purpose"},
    {"type": "t3.small", "vcpu": 2, "memory_gb": 2.0, "base_hourly_usd": 0.0208, "tier": "General Purpose"},
    {"type": "t3.medium", "vcpu": 2, "memory_gb": 4.0, "base_hourly_usd": 0.0416, "tier": "General Purpose"},
    {"type": "t3.large", "vcpu": 2, "memory_gb": 8.0, "base_hourly_usd": 0.0832, "tier": "General Purpose"},
    {"type": "m6i.large", "vcpu": 2, "memory_gb": 8.0, "base_hourly_usd": 0.0960, "tier": "Balanced Compute"},
    {"type": "c6i.large", "vcpu": 2, "memory_gb": 4.0, "base_hourly_usd": 0.0850, "tier": "Compute Optimized"},
    {"type": "r6i.large", "vcpu": 2, "memory_gb": 16.0, "base_hourly_usd": 0.1260, "tier": "Memory Optimized"},
]

INSTANCE_PRICE_MAP = {i["type"]: i["base_hourly_usd"] for i in EC2_INSTANCE_TYPES}

AMI_CATALOG = [
    {
        "id": "ami-ubuntu-2204-lts",
        "name": "Ubuntu Server 22.04 LTS (HVM)",
        "os": "ubuntu",
        "arch": "x86_64",
        "default_user": "ubuntu",
        "description": "Recommended for PHP, Laravel, Flask, Node.js, and WordPress",
    },
    {
        "id": "ami-ubuntu-2404-lts",
        "name": "Ubuntu Server 24.04 LTS (HVM)",
        "os": "ubuntu",
        "arch": "x86_64",
        "default_user": "ubuntu",
        "description": "Latest Ubuntu LTS with modern Python, Node, and Apache packages",
    },
    {
        "id": "ami-al2023-x86",
        "name": "Amazon Linux 2023 AMI (HVM)",
        "os": "amazon-linux",
        "arch": "x86_64",
        "default_user": "ec2-user",
        "description": "AWS-optimized Linux distribution with dnf package manager",
    },
]

APP_TYPES = [
    "PHP",
    "Laravel",
    "Python Flask",
    "Node.js",
    "WordPress",
]

DEFAULT_PORTS = {
    "PHP": 80,
    "Laravel": 80,
    "Python Flask": 5000,
    "Node.js": 3000,
    "WordPress": 80,
}

REQUIRED_FILES_BY_TYPE = {
    "PHP": ["index.php"],
    "Laravel": ["artisan", "composer.json"],
    "Python Flask": ["app.py", "requirements.txt"],
    "Node.js": ["package.json"],
    "WordPress": ["wp-config-sample.php", "index.php"],
}


def get_hourly_rate(instance_type: str, region: str = "us-east-1") -> float:
    base = INSTANCE_PRICE_MAP.get(instance_type, 0.0208)
    multiplier = REGION_MULTIPLIER.get(region, 1.0)
    return round(base * multiplier, 5)


def estimate_instance_cost(instance_type: str, region: str, running_hours: float) -> dict:
    hourly = get_hourly_rate(instance_type, region)
    safe_hours = max(0.0, float(running_hours))
    total = round(hourly * safe_hours, 4)
    return {
        "hourly_rate": round(hourly, 4),
        "daily_estimate": round(hourly * 24, 2),
        "monthly_estimate": round(hourly * 730, 2),
        "running_hours": round(safe_hours, 2),
        "estimated_total": round(total, 2),
    }
