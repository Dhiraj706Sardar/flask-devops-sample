import datetime as dt
import functools
import uuid

import jwt
from flask import current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from app.cache import get_cache


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return check_password_hash(password_hash, password)


def create_access_token(user_id: int, username: str) -> tuple[str, int]:
    expires_in = int(current_app.config["JWT_EXPIRES_SECONDS"])
    now = dt.datetime.now(dt.timezone.utc)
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


def revoke_token(jti: str, exp_timestamp: int | float) -> None:
    ttl = max(int(exp_timestamp - dt.datetime.now(dt.timezone.utc).timestamp()), 1)
    get_cache().set(f"revoked:{jti}", "1", ttl_seconds=ttl)


def is_token_revoked(jti: str) -> bool:
    return get_cache().get(f"revoked:{jti}") is not None


def require_auth(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid Authorization header"}), 401

        token = auth_header.split(" ", 1)[1].strip()
        if not token:
            return jsonify({"error": "Missing bearer token"}), 401

        try:
            payload = decode_access_token(token)
        except jwt.ExpiredSignatureError:
            return jsonify({"error": "Token has expired"}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": "Invalid token"}), 401

        if is_token_revoked(payload.get("jti", "")):
            return jsonify({"error": "Token has been revoked"}), 401

        g.current_user = {
            "id": int(payload["sub"]),
            "username": payload["username"],
            "jti": payload.get("jti", ""),
            "exp": payload.get("exp", 0),
        }
        return fn(*args, **kwargs)

    return wrapper
