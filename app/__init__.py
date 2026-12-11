from flask import Flask

from app.cache import CacheClient
from app.config import Config
from app.db import Database
from app.routes.auth import auth_bp
from app.routes.health import health_bp
from app.routes.tasks import tasks_bp
from app.routes.web import web_bp


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    db = Database(app.config["DATABASE_URL"])
    cache = CacheClient(app.config.get("REDIS_URL", ""))

    app.extensions["db"] = db
    app.extensions["cache"] = cache

    if not app.config.get("SKIP_DB_INIT", False):
        db.init_schema()

    app.register_blueprint(web_bp)
    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(tasks_bp)

    return app
