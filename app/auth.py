import datetime as dt
import functools
import uuid

import jwt
from flask import current_app, g, request
from werkzeug.security import check_password_hash, generate_password_hash

from app.cache import get_cache
from app.db import get_db
from app.middleware import json_error

ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "commenter": 2,
    "editor": 3,
    "admin": 4,
    "owner": 5,
}
VALID_ROLES: set[str] = set(ROLE_RANK.keys())


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return check_password_hash(password_hash, password)


def create_access_token(user_id: int, username: str) -> tuple[str, int]:
    expires_in = int(current_app.config["JWT_EXPIRES_SECONDS"])
    now = dt.datetime.now(dt.UTC)
    payload = {
        "sub": str(user_id),
        "username": username,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + dt.timedelta(seconds=expires_in),
    }
    token = jwt.encode(payload, current_app.config["JWT_SECRET"], algorithm="HS256")
    return token, expires_in


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, current_app.config["JWT_SECRET"], algorithms=["HS256"])


def revoke_token(jti: str, exp_timestamp: float) -> None:
    ttl = max(int(exp_timestamp - dt.datetime.now(dt.UTC).timestamp()), 1)
    get_cache().set(f"revoked:{jti}", "1", ttl_seconds=ttl)


def is_token_revoked(jti: str) -> bool:
    return get_cache().get(f"revoked:{jti}") is not None


def require_auth(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return json_error(401, "unauthorized", "Missing or invalid Authorization header")

        token = auth_header.split(" ", 1)[1].strip()
        if not token:
            return json_error(401, "unauthorized", "Missing bearer token")

        try:
            payload = decode_access_token(token)
        except jwt.ExpiredSignatureError:
            return json_error(401, "unauthorized", "Token has expired")
        except jwt.InvalidTokenError:
            return json_error(401, "unauthorized", "Invalid token")

        if is_token_revoked(payload.get("jti", "")):
            return json_error(401, "unauthorized", "Token has been revoked")

        g.current_user = {
            "id": int(payload["sub"]),
            "username": payload["username"],
            "jti": payload.get("jti", ""),
            "exp": payload.get("exp", 0),
        }
        return fn(*args, **kwargs)

    return wrapper


def require_workspace_role(*allowed_roles: str):
    """Verify workspace existence and current user's workspace role.

    Must be stacked below ``@require_auth`` so ``g.current_user`` is populated.
    """

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            workspace_id = kwargs["workspace_id"]
            db = get_db()
            workspace = db.fetch_one(
                "SELECT id FROM workspaces WHERE id = %s",
                (workspace_id,),
            )
            if workspace is None:
                return json_error(404, "not_found", "Workspace not found")

            member = db.fetch_one(
                "SELECT role FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
                (workspace_id, g.current_user["id"]),
            )
            if member is None:
                return json_error(403, "forbidden", "Workspace membership required")

            if allowed_roles and member["role"] not in allowed_roles:
                return json_error(403, "forbidden", "Insufficient workspace permissions")

            g.workspace_id = workspace_id
            g.workspace_role = member["role"]
            return fn(*args, **kwargs)

        return wrapper

    return decorator
