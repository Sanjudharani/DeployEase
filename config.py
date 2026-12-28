"""Application configuration for DeployEase.

Reads all sensitive settings from environment variables.
Never hardcode AWS keys, GitHub tokens, or database passwords here.
"""

from datetime import timedelta
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _build_database_uri() -> str:
    explicit = os.getenv("DATABASE_URL", "").strip()
    if explicit:
        return explicit

    # If MySQL password is provided, construct MySQL URI; otherwise default to local SQLite
    # only if explicitly requested via USE_SQLITE=true, else use MySQL URI template.
    if _as_bool(os.getenv("USE_SQLITE"), default=False):
        instance_dir = BASE_DIR / "instance"
        instance_dir.mkdir(exist_ok=True)
        return f"sqlite:///{(instance_dir / 'deployease.db').as_posix()}"

    db_user = os.getenv("DB_USER", "root")
    db_password = os.getenv("DB_PASSWORD", "")
    db_host = os.getenv("DB_HOST", "127.0.0.1")
    db_port = os.getenv("DB_PORT", "3306")
    db_name = os.getenv("DB_NAME", "deployease")
    return f"mysql+pymysql://{db_user}:{db_password}@{db_host}:{db_port}/{db_name}?charset=utf8mb4"


class Config:
    """Base configuration shared across environments."""

    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-this-secret-key-in-env-file")
    FERNET_KEY = os.getenv("FERNET_KEY", "")

    # Database
    SQLALCHEMY_DATABASE_URI = _build_database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 280,
    }

    # Session & Security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _as_bool(os.getenv("SESSION_COOKIE_SECURE"), default=False)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # AWS Configuration (explicit mock mode by default for safe local development)
    AWS_MOCK_MODE = _as_bool(os.getenv("AWS_MOCK_MODE"), default=True)
    AWS_DEFAULT_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "")
    AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    AWS_SESSION_TOKEN = os.getenv("AWS_SESSION_TOKEN", "")
    ALLOWED_SSH_CIDR = os.getenv("ALLOWED_SSH_CIDR", "203.0.113.10/32")

    # GitHub Configuration
    GITHUB_DEFAULT_TOKEN = os.getenv("GITHUB_DEFAULT_TOKEN", "")
    GITHUB_API_TIMEOUT = int(os.getenv("GITHUB_API_TIMEOUT", "10"))

    # Monitoring, Scheduler & Deployment Engine
    HEALTH_CHECK_INTERVAL_SECONDS = max(
        30, min(300, int(os.getenv("HEALTH_CHECK_INTERVAL_SECONDS", "45")))
    )
    HEALTH_CHECK_TIMEOUT_SECONDS = int(os.getenv("HEALTH_CHECK_TIMEOUT_SECONDS", "5"))
    SCHEDULER_POLL_INTERVAL_SECONDS = max(
        15, int(os.getenv("SCHEDULER_POLL_INTERVAL_SECONDS", "30"))
    )
    ENABLE_BACKGROUND_WORKERS = _as_bool(
        os.getenv("ENABLE_BACKGROUND_WORKERS"), default=True
    )
    DEPLOYMENT_STEP_DELAY_SECONDS = float(
        os.getenv("DEPLOYMENT_STEP_DELAY_SECONDS", "0.6")
    )

    # Cost Estimation Settings
    MONTHLY_BUDGET_USD = float(os.getenv("MONTHLY_BUDGET_USD", "100.00"))
    LONG_RUNNING_HOURS_THRESHOLD = float(
        os.getenv("LONG_RUNNING_HOURS_THRESHOLD", "168")
    )

    # Seeding
    AUTO_SEED_TEMPLATES = _as_bool(os.getenv("AUTO_SEED_TEMPLATES"), default=True)
    SEED_DEMO_DATA = _as_bool(os.getenv("SEED_DEMO_DATA"), default=False)

    # Paths
    TEMPLATES_SCRIPT_DIR = BASE_DIR / "scripts" / "templates"


class DevelopmentConfig(Config):
    DEBUG = _as_bool(os.getenv("FLASK_DEBUG"), default=True)


class TestingConfig(Config):
    TESTING = True
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    AWS_MOCK_MODE = True
    ENABLE_BACKGROUND_WORKERS = False
    DEPLOYMENT_STEP_DELAY_SECONDS = 0.0
    AUTO_SEED_TEMPLATES = True
    SECRET_KEY = "test-secret-key-for-pytest-only-32-chars"


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = True


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
