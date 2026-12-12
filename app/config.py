import os
import secrets
from collections.abc import Mapping
from typing import Any


class Config:
    """Application configuration loaded from environment variables."""

    APP_NAME = os.getenv("APP_NAME", "flask-devops-sample")
    APP_VERSION = os.getenv("APP_VERSION", "3.0.0")
    APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:////tmp/flask_tasks.db")
    REDIS_URL = os.getenv("REDIS_URL", "")
    JWT_SECRET = os.getenv("JWT_SECRET", secrets.token_urlsafe(32))
    JWT_EXPIRES_SECONDS = int(os.getenv("JWT_EXPIRES_SECONDS", "86400"))
    RATE_LIMIT_AUTH_PER_MIN = int(os.getenv("RATE_LIMIT_AUTH_PER_MIN", "20"))
    RATE_LIMIT_API_PER_MIN = int(os.getenv("RATE_LIMIT_API_PER_MIN", "120"))
    TRASH_RETENTION_DAYS = int(os.getenv("TRASH_RETENTION_DAYS", "30"))
    TESTING = False


def validate_config(config: Mapping[str, Any], *, jwt_explicit: bool | None = None) -> None:
    """Validate runtime configuration and reject insecure production JWT secrets."""
    app_env = str(config.get("APP_ENV", "development")).strip().lower()
    if app_env == "production" and not bool(config.get("TESTING", False)):
        if jwt_explicit is None:
            jwt_explicit = bool(os.getenv("JWT_SECRET", "").strip())
        secret = str(config.get("JWT_SECRET") or "").strip()
        if not jwt_explicit or not secret or secret.lower().startswith("change-me"):
            raise RuntimeError(
                "JWT_SECRET must be set to a secure non-placeholder value in production"
            )
