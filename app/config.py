import os
import secrets


class Config:
    """Application configuration loaded from environment variables."""

    APP_NAME = os.getenv("APP_NAME", "flask-devops-sample")
    APP_VERSION = os.getenv("APP_VERSION", "2.0.0")
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:////tmp/flask_tasks.db")
    REDIS_URL = os.getenv("REDIS_URL", "")
    JWT_SECRET = os.getenv("JWT_SECRET", secrets.token_urlsafe(32))
    JWT_EXPIRES_SECONDS = int(os.getenv("JWT_EXPIRES_SECONDS", "86400"))
    TESTING = False
