from flask import Blueprint, current_app, jsonify

from app.cache import get_cache
from app.db import get_db

health_bp = Blueprint("health", __name__)


@health_bp.get("/")
def root():
    """Return service metadata as JSON regardless of Accept header."""
    return (
        jsonify(
            {
                "application": current_app.config["APP_NAME"],
                "version": current_app.config["APP_VERSION"],
                "status": "running",
                "api_base": "/api",
            }
        ),
        200,
    )


@health_bp.get("/health")
def health():
    """Liveness probe: confirms the Flask/Gunicorn process is responsive."""
    return jsonify({"status": "healthy"}), 200


@health_bp.get("/ready")
def ready():
    """Readiness probe: confirms database and cache dependencies are reachable."""
    db_ok = get_db().ping()
    cache_ok = get_cache().ping()
    overall = db_ok and cache_ok
    status_code = 200 if overall else 503

    return (
        jsonify(
            {
                "status": "ready" if overall else "unavailable",
                "checks": {
                    "database": "ok" if db_ok else "error",
                    "cache": "ok" if cache_ok else "error",
                },
            }
        ),
        status_code,
    )


@health_bp.get("/api/info")
def info():
    """Return application metadata and active infrastructure backends."""
    db = get_db()
    cache = get_cache()
    return jsonify(
        {
            "application": current_app.config["APP_NAME"],
            "version": current_app.config["APP_VERSION"],
            "purpose": "Collaborative Workspace API (Stateless Flask + PostgreSQL + Redis)",
            "backends": {
                "database": "postgresql" if db.postgres else "sqlite",
                "cache": "redis" if cache.using_redis else "memory",
            },
        }
    )
