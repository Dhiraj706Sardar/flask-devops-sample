import re
import secrets

from flask import Blueprint, g, jsonify, request

from app.auth import VALID_ROLES, require_auth, require_workspace_role
from app.cache import get_cache
from app.db import (
    format_timestamp,
    get_db,
    is_unique_violation,
    slugify_workspace_name,
    utc_now_iso,
)
from app.middleware import json_error, rate_limit

workspaces_bp = Blueprint("workspaces", __name__, url_prefix="/api/workspaces")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _serialize_workspace(row: dict, role: str | None = None) -> dict:
    payload = {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "owner_id": row["owner_id"],
        "created_at": format_timestamp(row["created_at"]),
    }
    if role is not None:
        payload["role"] = role
    return payload


def _serialize_member(row: dict) -> dict:
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "email": row["email"],
        "role": row["role"],
        "created_at": format_timestamp(row["created_at"]),
    }


def _parse_pagination() -> tuple[int, int] | None:
    raw_limit = request.args.get("limit", "50")
    raw_offset = request.args.get("offset", "0")
    try:
        limit = int(raw_limit)
        offset = int(raw_offset)
    except ValueError:
        return None
    if limit < 1 or limit > 100 or offset < 0:
        return None
    return limit, offset


@workspaces_bp.get("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
def list_workspaces():
    pagination = _parse_pagination()
    if pagination is None:
        return json_error(
            400,
            "validation_error",
            "Invalid pagination parameters (1 <= limit <= 100, offset >= 0)",
        )
    limit, offset = pagination

    db = get_db()
    user_id = g.current_user["id"]
    count_row = db.fetch_one(
        "SELECT COUNT(*) AS cnt FROM workspace_members WHERE user_id = %s",
        (user_id,),
    )
    total = int(count_row["cnt"]) if count_row is not None else 0

    rows = db.fetch_all(
        """
        SELECT w.id, w.name, w.slug, w.owner_id, wm.role, w.created_at
        FROM workspaces w
        JOIN workspace_members wm ON wm.workspace_id = w.id
        WHERE wm.user_id = %s
        ORDER BY w.id ASC
        LIMIT %s OFFSET %s
        """,
        (user_id, limit, offset),
    )
    return jsonify(
        {
            "workspaces": [_serialize_workspace(row, role=row["role"]) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    )


@workspaces_bp.post("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
def create_workspace():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_name = data.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if len(name) < 1 or len(name) > 100:
        return json_error(
            400,
            "validation_error",
            "Workspace name must be between 1 and 100 characters",
        )

    explicit_slug = "slug" in data and data["slug"] is not None
    slug = ""
    if explicit_slug:
        raw_slug = data["slug"]
        slug = raw_slug.strip() if isinstance(raw_slug, str) else ""
        if not slug or len(slug) > 100 or not _SLUG_RE.fullmatch(slug):
            return json_error(
                400,
                "validation_error",
                "Slug must match ^[a-z0-9]+(?:-[a-z0-9]+)*$ and be at most 100 characters",
            )

    db = get_db()
    user_id = g.current_user["id"]
    if explicit_slug:
        try:
            with db.transaction() as conn:
                existing = db.fetch_one(
                    "SELECT id FROM workspaces WHERE slug = %s",
                    (slug,),
                    conn=conn,
                )
                if existing is not None:
                    return json_error(409, "conflict", "Workspace slug already exists")

                created_at = utc_now_iso()
                workspace = db.insert_returning(
                    """
                    INSERT INTO workspaces (name, slug, owner_id, created_at)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, name, slug, owner_id, created_at
                    """,
                    (name, slug, user_id, created_at),
                    conn=conn,
                )
                db.execute(
                    """
                    INSERT INTO workspace_members (workspace_id, user_id, role, created_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (workspace["id"], user_id, "owner", created_at),
                    conn=conn,
                )
        except Exception as exc:
            if is_unique_violation(exc):
                return json_error(409, "conflict", "Workspace slug already exists")
            raise
    else:
        base_slug = slugify_workspace_name(name, fallback="workspace")
        suffix = 2
        workspace = None
        last_exc: Exception | None = None
        for attempt in range(25):
            if attempt == 0:
                candidate = base_slug
            elif attempt < 5:
                candidate = f"{base_slug}-{suffix}"
                suffix += 1
            else:
                hex_base = base_slug[:80].rstrip("-") or "workspace"
                candidate = f"{hex_base}-{secrets.token_hex(3)}"

            try:
                with db.transaction() as conn:
                    if attempt == 0:
                        while (
                            db.fetch_one(
                                "SELECT id FROM workspaces WHERE slug = %s",
                                (candidate,),
                                conn=conn,
                            )
                            is not None
                        ):
                            candidate = f"{base_slug}-{suffix}"
                            suffix += 1

                    created_at = utc_now_iso()
                    workspace = db.insert_returning(
                        """
                        INSERT INTO workspaces (name, slug, owner_id, created_at)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id, name, slug, owner_id, created_at
                        """,
                        (name, candidate, user_id, created_at),
                        conn=conn,
                    )
                    db.execute(
                        """
                        INSERT INTO workspace_members (workspace_id, user_id, role, created_at)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (workspace["id"], user_id, "owner", created_at),
                        conn=conn,
                    )
                break
            except Exception as exc:
                if not is_unique_violation(exc):
                    raise
                last_exc = exc
        if workspace is None:
            assert last_exc is not None
            raise last_exc

    return (
        jsonify({"workspace": _serialize_workspace(workspace, role="owner")}),
        201,
    )


@workspaces_bp.get("/<int:workspace_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def get_workspace(workspace_id: int):
    db = get_db()
    workspace = db.fetch_one(
        "SELECT id, name, slug, owner_id, created_at FROM workspaces WHERE id = %s",
        (workspace_id,),
    )
    if workspace is None:
        return json_error(404, "not_found", "Workspace not found")

    members = db.fetch_all(
        """
        SELECT wm.user_id, u.username, u.email, wm.role, wm.created_at
        FROM workspace_members wm
        JOIN users u ON u.id = wm.user_id
        WHERE wm.workspace_id = %s
        ORDER BY wm.id ASC
        """,
        (workspace_id,),
    )
    return jsonify(
        {
            "workspace": _serialize_workspace(workspace),
            "role": g.workspace_role,
            "members": [_serialize_member(member) for member in members],
        }
    )


@workspaces_bp.patch("/<int:workspace_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin")
def update_workspace(workspace_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    has_name = "name" in data
    has_slug = "slug" in data

    new_name = None
    if has_name:
        raw_name = data["name"]
        new_name = raw_name.strip() if isinstance(raw_name, str) else ""
        if len(new_name) < 1 or len(new_name) > 100:
            return json_error(
                400,
                "validation_error",
                "Workspace name must be between 1 and 100 characters",
            )

    new_slug = None
    if has_slug:
        raw_slug = data["slug"]
        new_slug = raw_slug.strip() if isinstance(raw_slug, str) else ""
        if not new_slug or len(new_slug) > 100 or not _SLUG_RE.fullmatch(new_slug):
            return json_error(
                400,
                "validation_error",
                "Slug must match ^[a-z0-9]+(?:-[a-z0-9]+)*$ and be at most 100 characters",
            )

    db = get_db()
    try:
        with db.transaction() as conn:
            workspace = db.fetch_one(
                "SELECT id, name, slug, owner_id, created_at FROM workspaces WHERE id = %s",
                (workspace_id,),
                conn=conn,
            )
            if workspace is None:
                return json_error(404, "not_found", "Workspace not found")

            final_name = new_name if has_name and new_name is not None else workspace["name"]
            final_slug = new_slug if has_slug and new_slug is not None else workspace["slug"]

            if has_slug and final_slug != workspace["slug"]:
                collision = db.fetch_one(
                    "SELECT id FROM workspaces WHERE slug = %s AND id != %s",
                    (final_slug, workspace_id),
                    conn=conn,
                )
                if collision is not None:
                    return json_error(409, "conflict", "Workspace slug already exists")

            if has_name or has_slug:
                db.execute(
                    "UPDATE workspaces SET name = %s, slug = %s WHERE id = %s",
                    (final_name, final_slug, workspace_id),
                    conn=conn,
                )
                workspace = db.fetch_one(
                    "SELECT id, name, slug, owner_id, created_at FROM workspaces WHERE id = %s",
                    (workspace_id,),
                    conn=conn,
                )
    except Exception as exc:
        if is_unique_violation(exc):
            return json_error(409, "conflict", "Workspace slug already exists")
        raise

    return jsonify({"workspace": _serialize_workspace(workspace)})


@workspaces_bp.delete("/<int:workspace_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner")
def delete_workspace(workspace_id: int):
    db = get_db()
    db.execute("DELETE FROM workspaces WHERE id = %s", (workspace_id,))
    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"deleted": True, "id": workspace_id})


@workspaces_bp.post("/<int:workspace_id>/members")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin")
def add_member(workspace_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_role = data.get("role")
    role = raw_role.strip() if isinstance(raw_role, str) else ""
    if role not in VALID_ROLES:
        return json_error(400, "validation_error", "Invalid workspace role")

    if role == "owner" and g.workspace_role != "owner":
        return json_error(
            403,
            "forbidden",
            "Only workspace owners can assign the owner role",
        )

    raw_email = data.get("email")
    raw_username = data.get("username")
    email = raw_email.strip().lower() if isinstance(raw_email, str) else ""
    username = raw_username.strip() if isinstance(raw_username, str) else ""

    if not email and not username:
        return json_error(400, "validation_error", "Email or username is required")

    db = get_db()
    if email:
        target = db.fetch_one(
            "SELECT id, username, email FROM users WHERE email = %s",
            (email,),
        )
    else:
        target = db.fetch_one(
            "SELECT id, username, email FROM users WHERE username = %s",
            (username,),
        )

    if target is None:
        return json_error(404, "not_found", "User not found")

    try:
        with db.transaction() as conn:
            existing = db.fetch_one(
                "SELECT id FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
                (workspace_id, target["id"]),
                conn=conn,
            )
            if existing is not None:
                return json_error(
                    409,
                    "conflict",
                    "User is already a member of this workspace",
                )

            created_at = utc_now_iso()
            db.execute(
                """
                INSERT INTO workspace_members (workspace_id, user_id, role, created_at)
                VALUES (%s, %s, %s, %s)
                """,
                (workspace_id, target["id"], role, created_at),
                conn=conn,
            )
    except Exception as exc:
        if is_unique_violation(exc):
            return json_error(
                409,
                "conflict",
                "User is already a member of this workspace",
            )
        raise

    return (
        jsonify(
            {
                "member": {
                    "user_id": target["id"],
                    "username": target["username"],
                    "email": target["email"],
                    "role": role,
                    "created_at": format_timestamp(created_at),
                }
            }
        ),
        201,
    )


@workspaces_bp.patch("/<int:workspace_id>/members/<int:user_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin")
def update_member_role(workspace_id: int, user_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_role = data.get("role")
    role = raw_role.strip() if isinstance(raw_role, str) else ""
    if role not in VALID_ROLES:
        return json_error(400, "validation_error", "Invalid workspace role")

    db = get_db()
    with db.transaction() as conn:
        target = db.fetch_one(
            """
            SELECT wm.id, wm.user_id, wm.role, wm.created_at, u.username, u.email
            FROM workspace_members wm
            JOIN users u ON u.id = wm.user_id
            WHERE wm.workspace_id = %s AND wm.user_id = %s
            """,
            (workspace_id, user_id),
            conn=conn,
        )
        if target is None:
            return json_error(404, "not_found", "Workspace member not found")

        if g.workspace_role != "owner":
            if target["role"] == "owner":
                return json_error(
                    403,
                    "forbidden",
                    "Only workspace owners can modify an owner",
                )
            if role == "owner":
                return json_error(
                    403,
                    "forbidden",
                    "Only workspace owners can assign the owner role",
                )

        if target["role"] == "owner" and role != "owner":
            other_owners = db.fetch_all(
                """
                SELECT user_id
                FROM workspace_members
                WHERE workspace_id = %s AND role = %s AND user_id != %s
                ORDER BY id ASC
                """,
                (workspace_id, "owner", user_id),
                conn=conn,
            )
            if not other_owners:
                return json_error(
                    409,
                    "last_owner_protected",
                    "Cannot demote the sole remaining workspace owner",
                )

            workspace = db.fetch_one(
                "SELECT owner_id FROM workspaces WHERE id = %s",
                (workspace_id,),
                conn=conn,
            )
            if workspace is not None and workspace["owner_id"] == user_id:
                db.execute(
                    "UPDATE workspaces SET owner_id = %s WHERE id = %s",
                    (other_owners[0]["user_id"], workspace_id),
                    conn=conn,
                )

        db.execute(
            "UPDATE workspace_members SET role = %s WHERE workspace_id = %s AND user_id = %s",
            (role, workspace_id, user_id),
            conn=conn,
        )

    return jsonify(
        {
            "member": {
                "user_id": target["user_id"],
                "username": target["username"],
                "email": target["email"],
                "role": role,
                "created_at": format_timestamp(target["created_at"]),
            }
        }
    )


@workspaces_bp.delete("/<int:workspace_id>/members/<int:user_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def remove_member(workspace_id: int, user_id: int):
    db = get_db()
    with db.transaction() as conn:
        target = db.fetch_one(
            """
            SELECT id, user_id, role
            FROM workspace_members
            WHERE workspace_id = %s AND user_id = %s
            """,
            (workspace_id, user_id),
            conn=conn,
        )
        if target is None:
            return json_error(404, "not_found", "Workspace member not found")

        is_self = user_id == g.current_user["id"]
        if not is_self and g.workspace_role not in ("owner", "admin"):
            return json_error(403, "forbidden", "Insufficient workspace permissions")

        if not is_self and g.workspace_role != "owner" and target["role"] == "owner":
            return json_error(
                403,
                "forbidden",
                "Only workspace owners can remove an owner",
            )

        if target["role"] == "owner":
            other_owners = db.fetch_all(
                """
                SELECT user_id
                FROM workspace_members
                WHERE workspace_id = %s AND role = %s AND user_id != %s
                ORDER BY id ASC
                """,
                (workspace_id, "owner", user_id),
                conn=conn,
            )
            if not other_owners:
                return json_error(
                    409,
                    "last_owner_protected",
                    "Cannot remove the sole remaining workspace owner",
                )

            workspace = db.fetch_one(
                "SELECT owner_id FROM workspaces WHERE id = %s",
                (workspace_id,),
                conn=conn,
            )
            if workspace is not None and workspace["owner_id"] == user_id:
                db.execute(
                    "UPDATE workspaces SET owner_id = %s WHERE id = %s",
                    (other_owners[0]["user_id"], workspace_id),
                    conn=conn,
                )

        db.execute(
            "DELETE FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
            (workspace_id, user_id),
            conn=conn,
        )

    return jsonify({"removed": True, "user_id": user_id})
