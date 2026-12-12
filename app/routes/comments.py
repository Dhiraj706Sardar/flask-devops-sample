from typing import Any

from flask import Blueprint, g, jsonify, request

from app.auth import VALID_ROLES, require_auth, require_workspace_role
from app.db import format_timestamp, get_db, utc_now_iso
from app.middleware import json_error, rate_limit

comments_bp = Blueprint(
    "comments",
    __name__,
    url_prefix="/api/workspaces/<int:workspace_id>/comments",
)

VALID_TARGET_TYPES = {"page", "task"}

_COMMENT_COLUMNS = (
    "id, workspace_id, target_type, target_id, parent_comment_id, "
    "author_id, body, is_resolved, created_at, updated_at"
)


def _serialize_comment(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "target_type": row["target_type"],
        "target_id": row["target_id"],
        "parent_comment_id": row["parent_comment_id"],
        "author_id": row["author_id"],
        "body": row["body"],
        "is_resolved": bool(row["is_resolved"]),
        "created_at": format_timestamp(row["created_at"]),
        "updated_at": format_timestamp(row["updated_at"]),
    }


def _parse_bool_arg(raw: str | None) -> bool | None:
    if raw is None or raw == "":
        return None
    lowered = raw.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    return None


def _fetch_target(
    db: Any,
    workspace_id: int,
    target_type: str,
    target_id: int,
    conn: Any = None,
) -> dict[str, Any] | None:
    table = "pages" if target_type == "page" else "tasks"
    return db.fetch_one(
        f"SELECT id, is_trashed FROM {table} WHERE id = %s AND workspace_id = %s",
        (target_id, workspace_id),
        conn=conn,
    )


@comments_bp.get("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def list_comments(workspace_id: int):
    target_type = request.args.get("target_type", "").strip()
    raw_target_id = request.args.get("target_id", "").strip()

    if target_type not in VALID_TARGET_TYPES or not raw_target_id:
        return json_error(
            400,
            "validation_error",
            "target_type ('page' or 'task') and target_id are required",
        )

    try:
        target_id = int(raw_target_id)
    except ValueError:
        return json_error(400, "validation_error", "target_id must be an integer")

    raw_resolved = request.args.get("resolved", "").strip()
    resolved_val: bool | None = None
    if raw_resolved:
        resolved_val = _parse_bool_arg(raw_resolved)
        if resolved_val is None:
            return json_error(400, "validation_error", "resolved must be 'true' or 'false'")

    db = get_db()
    target = _fetch_target(db, workspace_id, target_type, target_id)
    if target is None:
        return json_error(404, "not_found", f"{target_type.capitalize()} not found in workspace")

    conditions = ["workspace_id = %s", "target_type = %s", "target_id = %s"]
    params: list[Any] = [workspace_id, target_type, target_id]
    if resolved_val is not None:
        conditions.append("is_resolved = %s")
        params.append(resolved_val)

    where_clause = " AND ".join(conditions)
    rows = db.fetch_all(
        f"""
        SELECT {_COMMENT_COLUMNS}
        FROM comments
        WHERE {where_clause}
        ORDER BY created_at ASC, id ASC
        """,
        tuple(params),
    )
    return jsonify({"comments": [_serialize_comment(row) for row in rows]})


@comments_bp.post("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor", "commenter")
def create_comment(workspace_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_target_type = data.get("target_type")
    target_type = raw_target_type.strip() if isinstance(raw_target_type, str) else ""
    if target_type not in VALID_TARGET_TYPES:
        return json_error(
            400,
            "validation_error",
            "target_type must be 'page' or 'task'",
        )

    target_id = data.get("target_id")
    if isinstance(target_id, bool) or not isinstance(target_id, int):
        return json_error(400, "validation_error", "target_id must be an integer")

    raw_body = data.get("body")
    body = raw_body.strip() if isinstance(raw_body, str) else ""
    if not body or len(body) > 2000:
        return json_error(
            400,
            "validation_error",
            "Comment body must be between 1 and 2000 characters",
        )

    parent_comment_id = data.get("parent_comment_id")
    if parent_comment_id is not None and (
        isinstance(parent_comment_id, bool) or not isinstance(parent_comment_id, int)
    ):
        return json_error(
            400,
            "validation_error",
            "parent_comment_id must be an integer or null",
        )

    db = get_db()
    with db.transaction() as conn:
        target = _fetch_target(db, workspace_id, target_type, target_id, conn=conn)
        if target is None:
            return json_error(
                404,
                "not_found",
                f"{target_type.capitalize()} not found in workspace",
            )
        if bool(target["is_trashed"]):
            return json_error(
                409,
                "conflict",
                f"Cannot comment on a trashed {target_type}",
            )

        if parent_comment_id is not None:
            parent = db.fetch_one(
                """
                SELECT id, target_type, target_id, parent_comment_id
                FROM comments
                WHERE id = %s AND workspace_id = %s
                """,
                (parent_comment_id, workspace_id),
                conn=conn,
            )
            if parent is None:
                return json_error(404, "not_found", "Parent comment not found in workspace")
            if parent["target_type"] != target_type or parent["target_id"] != target_id:
                return json_error(
                    400,
                    "validation_error",
                    "Parent comment does not belong to the same target",
                )
            if parent["parent_comment_id"] is not None:
                return json_error(
                    400,
                    "validation_error",
                    "Replies are limited to 1 level of nesting",
                )

        now = utc_now_iso()
        row = db.insert_returning(
            f"""
            INSERT INTO comments (
                workspace_id, target_type, target_id, parent_comment_id,
                author_id, body, is_resolved, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {_COMMENT_COLUMNS}
            """,
            (
                workspace_id,
                target_type,
                target_id,
                parent_comment_id,
                g.current_user["id"],
                body,
                False,
                now,
                now,
            ),
            conn=conn,
        )

    return jsonify({"comment": _serialize_comment(row)}), 201


@comments_bp.patch("/<int:comment_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor", "commenter")
def update_comment(workspace_id: int, comment_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    db = get_db()
    with db.transaction() as conn:
        existing = db.fetch_one(
            f"""
            SELECT {_COMMENT_COLUMNS}
            FROM comments
            WHERE id = %s AND workspace_id = %s
            """,
            (comment_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Comment not found")

        user_id = g.current_user["id"]
        role = g.workspace_role
        is_author = existing["author_id"] == user_id

        if "body" in data:
            if not is_author and role not in ("owner", "admin"):
                return json_error(
                    403,
                    "forbidden",
                    "Only the comment author, admin, or owner can edit this comment",
                )
            raw_body = data["body"]
            body = raw_body.strip() if isinstance(raw_body, str) else ""
            if not body or len(body) > 2000:
                return json_error(
                    400,
                    "validation_error",
                    "Comment body must be between 1 and 2000 characters",
                )
        else:
            body = existing["body"]

        if "is_resolved" in data:
            if not is_author and role not in ("owner", "admin", "editor"):
                return json_error(
                    403,
                    "forbidden",
                    "Insufficient permissions to change comment resolution state",
                )
            if not isinstance(data["is_resolved"], bool):
                return json_error(
                    400,
                    "validation_error",
                    "is_resolved must be a boolean",
                )
            is_resolved = data["is_resolved"]
        else:
            is_resolved = bool(existing["is_resolved"])

        updated_at = utc_now_iso(after=format_timestamp(existing["updated_at"]))
        db.execute(
            """
            UPDATE comments
            SET body = %s,
                is_resolved = %s,
                updated_at = %s
            WHERE id = %s AND workspace_id = %s
            """,
            (body, is_resolved, updated_at, comment_id, workspace_id),
            conn=conn,
        )
        updated = db.fetch_one(
            f"""
            SELECT {_COMMENT_COLUMNS}
            FROM comments
            WHERE id = %s AND workspace_id = %s
            """,
            (comment_id, workspace_id),
            conn=conn,
        )

    return jsonify({"comment": _serialize_comment(updated)})


@comments_bp.delete("/<int:comment_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor", "commenter")
def delete_comment(workspace_id: int, comment_id: int):
    db = get_db()
    with db.transaction() as conn:
        existing = db.fetch_one(
            "SELECT id, author_id FROM comments WHERE id = %s AND workspace_id = %s",
            (comment_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Comment not found")

        if existing["author_id"] != g.current_user["id"] and g.workspace_role not in (
            "owner",
            "admin",
        ):
            return json_error(
                403,
                "forbidden",
                "Only the comment author, admin, or owner can delete this comment",
            )

        db.execute(
            "DELETE FROM comments WHERE id = %s AND workspace_id = %s",
            (comment_id, workspace_id),
            conn=conn,
        )

    return jsonify({"deleted": True, "id": comment_id})
