from flask import Blueprint, g, jsonify, request

from app.auth import (
    create_access_token,
    hash_password,
    require_auth,
    revoke_token,
    verify_password,
)
from app.db import get_db

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _serialize_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "created_at": str(user["created_at"]),
    }


@auth_bp.post("/register")
def register():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if len(username) < 3 or len(username) > 80:
        return jsonify({"error": "Username must be between 3 and 80 characters"}), 400
    if "@" not in email or "." not in email or len(email) > 120:
        return jsonify({"error": "A valid email address is required"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    db = get_db()
    existing = db.fetch_one(
        "SELECT id FROM users WHERE username = %s OR email = %s",
        (username, email),
    )
    if existing is not None:
        return jsonify({"error": "Username or email is already registered"}), 409

    user = db.insert_returning(
        """
        INSERT INTO users (username, email, password_hash)
        VALUES (%s, %s, %s)
        RETURNING id, username, email, created_at
        """,
        (username, email, hash_password(password)),
    )

    token, expires_in = create_access_token(user["id"], user["username"])
    return (
        jsonify(
            {
                "access_token": token,
                "token_type": "Bearer",
                "expires_in": expires_in,
                "user": _serialize_user(user),
            }
        ),
        201,
    )


@auth_bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    identifier = (data.get("username") or data.get("email") or "").strip()
    password = data.get("password") or ""

    if not identifier or not password:
        return jsonify({"error": "Username/email and password are required"}), 400

    db = get_db()
    user = db.fetch_one(
        "SELECT id, username, email, password_hash, created_at FROM users WHERE username = %s OR email = %s",
        (identifier, identifier.lower()),
    )
    if user is None or not verify_password(password, user["password_hash"]):
        return jsonify({"error": "Invalid credentials"}), 401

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
def logout():
    revoke_token(g.current_user["jti"], g.current_user["exp"])
    return jsonify({"message": "Logged out successfully"})


@auth_bp.get("/me")
@require_auth
def me():
    db = get_db()
    user = db.fetch_one(
        "SELECT id, username, email, created_at FROM users WHERE id = %s",
        (g.current_user["id"],),
    )
    if user is None:
        return jsonify({"error": "User not found"}), 404
    return jsonify({"user": _serialize_user(user)})
