from flask import Blueprint, g, jsonify, request

from app.auth import (
    create_access_token,
    hash_password,
    require_auth,
    revoke_token,
    verify_password,
)
from app.db import (
    format_timestamp,
    get_db,
    is_unique_violation,
    provision_personal_workspace,
    utc_now_iso,
)
from app.middleware import json_error, rate_limit

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _serialize_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "created_at": format_timestamp(user["created_at"]),
    }


@auth_bp.post("/register")
@rate_limit("RATE_LIMIT_AUTH_PER_MIN", "auth")
def register():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_username = data.get("username")
    raw_email = data.get("email")
    raw_password = data.get("password")

    username = raw_username.strip() if isinstance(raw_username, str) else ""
    email = raw_email.strip().lower() if isinstance(raw_email, str) else ""
    password = raw_password if isinstance(raw_password, str) else ""

    if len(username) < 3 or len(username) > 80:
        return json_error(
            400,
            "validation_error",
            "Username must be between 3 and 80 characters",
        )
    if "@" not in email or "." not in email or len(email) > 120:
        return json_error(400, "validation_error", "A valid email address is required")
    if len(password) < 6:
        return json_error(
            400,
            "validation_error",
            "Password must be at least 6 characters",
        )

    db = get_db()
    try:
        with db.transaction() as conn:
            existing = db.fetch_one(
                "SELECT id FROM users WHERE username = %s OR email = %s",
                (username, email),
                conn=conn,
            )
            if existing is not None:
                return json_error(409, "conflict", "Username or email is already registered")

            created_at = utc_now_iso()
            user = db.insert_returning(
                """
                INSERT INTO users (username, email, password_hash, created_at)
                VALUES (%s, %s, %s, %s)
                RETURNING id, username, email, created_at
                """,
                (username, email, hash_password(password), created_at),
                conn=conn,
            )
            default_workspace = provision_personal_workspace(
                db,
                user["id"],
                user["username"],
                conn=conn,
            )
    except Exception as exc:
        if is_unique_violation(exc):
            return json_error(409, "conflict", "Username or email is already registered")
        raise

    token, expires_in = create_access_token(user["id"], user["username"])
    return (
        jsonify(
            {
                "access_token": token,
                "token_type": "Bearer",
                "expires_in": expires_in,
                "user": _serialize_user(user),
                "default_workspace": default_workspace,
            }
        ),
        201,
    )


@auth_bp.post("/login")
@rate_limit("RATE_LIMIT_AUTH_PER_MIN", "auth")
def login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_identifier = data.get("username") or data.get("email")
    raw_password = data.get("password")
    identifier = raw_identifier.strip() if isinstance(raw_identifier, str) else ""
    password = raw_password if isinstance(raw_password, str) else ""

    if not identifier or not password:
        return json_error(
            400,
            "validation_error",
            "Username/email and password are required",
        )

    db = get_db()
    user = db.fetch_one(
        "SELECT id, username, email, password_hash, created_at FROM users WHERE username = %s OR email = %s",
        (identifier, identifier.lower()),
    )
    if user is None or not verify_password(password, user["password_hash"]):
        return json_error(401, "unauthorized", "Invalid credentials")

    token, expires_in = create_access_token(user["id"], user["username"])
    return jsonify(
        {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "user": _serialize_user(user),
        }
    )


@auth_bp.post("/logout")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
def logout():
    revoke_token(g.current_user["jti"], g.current_user["exp"])
    return jsonify({"message": "Logged out successfully"})


@auth_bp.get("/me")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
def me():
    db = get_db()
    user = db.fetch_one(
        "SELECT id, username, email, created_at FROM users WHERE id = %s",
        (g.current_user["id"],),
    )
    if user is None:
        return json_error(404, "not_found", "User not found")
    return jsonify({"user": _serialize_user(user)})
