import os

from flask import Flask

from app.cache import CacheClient
from app.config import Config, validate_config
from app.db import Database
from app.middleware import register_middleware
from app.routes.auth import auth_bp
from app.routes.comments import comments_bp
from app.routes.health import health_bp
from app.routes.pages import pages_bp
from app.routes.tasks import tasks_bp
from app.routes.workspaces import workspaces_bp


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    jwt_explicit = bool(test_config and "JWT_SECRET" in test_config) or bool(
        os.getenv("JWT_SECRET", "").strip()
    )
    validate_config(app.config, jwt_explicit=jwt_explicit)

    db = Database(app.config["DATABASE_URL"])
    cache = CacheClient(app.config.get("REDIS_URL", ""))

    app.extensions["db"] = db
    app.extensions["cache"] = cache

    if not app.config.get("SKIP_DB_INIT", False):
        db.init_schema()

    register_middleware(app)

    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(workspaces_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(comments_bp)

    return app
