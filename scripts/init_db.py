"""Database initialization script for DeployEase.

Supports both MySQL (primary SRS database) and local SQLite (when USE_SQLITE=true).
Usage:
    python scripts/init_db.py
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")


def ensure_mysql_database_exists() -> None:
    db_url = os.getenv("DATABASE_URL", "")
    if db_url.startswith("sqlite") or os.getenv("USE_SQLITE", "").lower() in ("1", "true", "yes"):
        return

    import pymysql

    host = os.getenv("DB_HOST", "127.0.0.1")
    port = int(os.getenv("DB_PORT", "3306"))
    user = os.getenv("DB_USER", "root")
    password = os.getenv("DB_PASSWORD", "")
    db_name = os.getenv("DB_NAME", "deployease")

    conn = pymysql.connect(host=host, port=port, user=user, password=password, charset="utf8mb4")
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        print(f"[DeployEase] Ensured MySQL database '{db_name}' exists.")
    finally:
        conn.close()


def main() -> None:
    ensure_mysql_database_exists()
    from app import create_app
    from app.extensions import db
    from app.services.seed_service import ensure_default_admin_from_env, seed_templates_and_settings

    app = create_app()
    with app.app_context():
        db.create_all()
        seed_templates_and_settings()
        admin = ensure_default_admin_from_env()
        print("[DeployEase] All database tables created and predefined templates seeded.")
        if admin:
            print(f"[DeployEase] Admin account ensured: {admin.email}")


if __name__ == "__main__":
    main()
