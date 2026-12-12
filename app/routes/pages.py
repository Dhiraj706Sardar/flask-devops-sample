import datetime as dt
import json
from collections import deque
from typing import Any

from flask import Blueprint, current_app, g, jsonify, request

from app.auth import VALID_ROLES, require_auth, require_workspace_role
from app.cache import get_cache
from app.db import format_timestamp, get_db, utc_now_iso
from app.middleware import json_error, rate_limit

pages_bp = Blueprint(
    "pages",
    __name__,
    url_prefix="/api/workspaces/<int:workspace_id>/pages",
)

VALID_BLOCK_TYPES = {
    "paragraph",
    "heading_1",
    "heading_2",
    "heading_3",
    "bulleted_list",
    "numbered_list",
    "to_do",
    "code",
    "quote",
    "callout",
    "divider",
}

MAX_BLOCKS_COUNT = 500
MAX_BLOCKS_BYTES = 262144
MAX_PAGE_DEPTH = 20


def _compute_trash_metadata(row: dict[str, Any]) -> tuple[str | None, int, str | None]:
    is_trashed = bool(row["is_trashed"])
    retention_days = int(current_app.config.get("TRASH_RETENTION_DAYS", 30))
    deleted_at = format_timestamp(row["deleted_at"])
    expires_at: str | None = None
    if is_trashed and deleted_at is not None:
        try:
            deleted_dt = dt.datetime.fromisoformat(deleted_at.replace("Z", "+00:00"))
            expires_at = format_timestamp(deleted_dt + dt.timedelta(days=retention_days))
        except ValueError:
            expires_at = None
    return deleted_at, retention_days, expires_at


def _serialize_page(row: dict[str, Any], *, include_blocks: bool = False) -> dict[str, Any]:
    deleted_at, retention_days, expires_at = _compute_trash_metadata(row)
    payload: dict[str, Any] = {
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "parent_id": row["parent_id"],
        "title": row["title"],
        "icon": row["icon"],
        "is_favorite": bool(row["is_favorite"]),
        "is_trashed": bool(row["is_trashed"]),
        "deleted_at": deleted_at,
        "retention_days": retention_days,
        "expires_at": expires_at,
        "created_by": row["created_by"],
        "updated_by": row["updated_by"],
        "created_at": format_timestamp(row["created_at"]),
        "updated_at": format_timestamp(row["updated_at"]),
    }
    if include_blocks:
        raw_blocks = row.get("content_blocks_json") or "[]"
        try:
            parsed_blocks = json.loads(raw_blocks)
            payload["blocks"] = parsed_blocks if isinstance(parsed_blocks, list) else []
        except (TypeError, json.JSONDecodeError):
            payload["blocks"] = []
    return payload


def _parse_bool_arg(raw: str | None) -> bool | None:
    if raw is None or raw == "":
        return None
    lowered = raw.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    return None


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


def _validate_blocks(blocks: Any) -> tuple[str | None, Any]:
    if not isinstance(blocks, list):
        return None, json_error(400, "validation_error", "Blocks must be a list")
    if len(blocks) > MAX_BLOCKS_COUNT:
        return None, json_error(
            400,
            "validation_error",
            f"A page may contain at most {MAX_BLOCKS_COUNT} blocks",
        )

    normalized: list[dict[str, Any]] = []
    for idx, block in enumerate(blocks):
        if not isinstance(block, dict):
            return None, json_error(
                400,
                "validation_error",
                f"Block at index {idx} must be an object",
            )
        block_id = block.get("id")
        if not isinstance(block_id, str) or not block_id.strip():
            return None, json_error(
                400,
                "validation_error",
                f"Block at index {idx} must have a non-empty string id",
            )
        block_type = block.get("type")
        if not isinstance(block_type, str) or block_type not in VALID_BLOCK_TYPES:
            return None, json_error(
                400,
                "validation_error",
                f"Block at index {idx} has an invalid type",
            )

        block_copy = dict(block)
        if "content" not in block_copy or block_copy["content"] is None:
            if block_type == "divider":
                block_copy["content"] = {}
            else:
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} requires content",
                )
        else:
            content = block_copy["content"]
            if not isinstance(content, (str, dict)):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} content must be a string or object",
                )

        content_val = block_copy["content"]
        if block_type == "to_do":
            if "checked" in block_copy and not isinstance(block_copy["checked"], bool):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} checked attribute must be a boolean",
                )
            if (
                isinstance(content_val, dict)
                and "checked" in content_val
                and not isinstance(content_val["checked"], bool)
            ):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} content.checked must be a boolean",
                )
        elif block_type == "code":
            if "language" in block_copy and not isinstance(block_copy["language"], str):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} language attribute must be a string",
                )
            if (
                isinstance(content_val, dict)
                and "language" in content_val
                and not isinstance(content_val["language"], str)
            ):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} content.language must be a string",
                )
        elif block_type == "callout":
            if "icon" in block_copy and not isinstance(block_copy["icon"], str):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} icon attribute must be a string",
                )
            if (
                isinstance(content_val, dict)
                and "icon" in content_val
                and not isinstance(content_val["icon"], str)
            ):
                return None, json_error(
                    400,
                    "validation_error",
                    f"Block at index {idx} content.icon must be a string",
                )

        normalized.append(block_copy)

    try:
        serialized = json.dumps(normalized, allow_nan=False)
    except (TypeError, ValueError):
        return None, json_error(
            400,
            "validation_error",
            "Blocks contain invalid or non-standard JSON values",
        )
    if len(serialized.encode("utf-8")) > MAX_BLOCKS_BYTES:
        return None, json_error(
            400,
            "validation_error",
            f"Serialized blocks payload exceeds {MAX_BLOCKS_BYTES} bytes",
        )
    return serialized, None


def _compute_subtree_depth(
    db: Any,
    workspace_id: int,
    root_page_id: int,
    conn: Any = None,
) -> int:
    rows = db.fetch_all(
        "SELECT id, parent_id FROM pages WHERE workspace_id = %s",
        (workspace_id,),
        conn=conn,
    )
    children_map: dict[int | None, list[int]] = {}
    for row in rows:
        children_map.setdefault(row["parent_id"], []).append(row["id"])

    max_depth = 1
    visited: set[int] = {root_page_id}
    queue: deque[tuple[int, int]] = deque([(root_page_id, 1)])
    while queue:
        current_id, depth = queue.popleft()
        if depth > max_depth:
            max_depth = depth
        for child_id in children_map.get(current_id, []):
            if child_id not in visited:
                visited.add(child_id)
                queue.append((child_id, depth + 1))
    return max_depth


def _validate_parent(
    db: Any,
    workspace_id: int,
    page_id: int | None,
    new_parent_id: Any,
    conn: Any = None,
):
    if new_parent_id is None:
        return None

    if isinstance(new_parent_id, bool) or not isinstance(new_parent_id, int):
        return json_error(400, "validation_error", "parent_id must be an integer or null")

    if page_id is not None and new_parent_id == page_id:
        return json_error(409, "cycle_detected", "A page cannot be its own parent")

    target_parent = db.fetch_one(
        "SELECT id, parent_id, is_trashed FROM pages WHERE id = %s AND workspace_id = %s",
        (new_parent_id, workspace_id),
        conn=conn,
    )
    if target_parent is None:
        return json_error(404, "not_found", "Parent page not found in workspace")
    if bool(target_parent["is_trashed"]):
        return json_error(
            409,
            "cannot_nest_under_trashed_page",
            "Cannot nest a page under a trashed parent page",
        )

    ancestor_count = 0
    visited: set[int] = set()
    cursor_row: dict[str, Any] | None = target_parent
    while cursor_row is not None:
        curr_id = cursor_row["id"]
        if page_id is not None and curr_id == page_id:
            return json_error(409, "cycle_detected", "Parent assignment creates a cycle")
        if curr_id in visited:
            return json_error(409, "cycle_detected", "Cycle detected in page hierarchy")
        visited.add(curr_id)
        ancestor_count += 1
        next_parent_id = cursor_row["parent_id"]
        if next_parent_id is None:
            break
        cursor_row = db.fetch_one(
            "SELECT id, parent_id, is_trashed FROM pages WHERE id = %s AND workspace_id = %s",
            (next_parent_id, workspace_id),
            conn=conn,
        )

    subtree_depth = (
        _compute_subtree_depth(db, workspace_id, page_id, conn=conn)
        if page_id is not None
        else 1
    )
    if ancestor_count + subtree_depth > MAX_PAGE_DEPTH:
        return json_error(
            400,
            "validation_error",
            f"Maximum page nesting depth of {MAX_PAGE_DEPTH} exceeded",
        )
    return None


def _collect_subtree_ids(
    db: Any,
    workspace_id: int,
    root_page_id: int,
    conn: Any = None,
) -> list[int]:
    rows = db.fetch_all(
        "SELECT id, parent_id FROM pages WHERE workspace_id = %s",
        (workspace_id,),
        conn=conn,
    )
    children_map: dict[int | None, list[int]] = {}
    for row in rows:
        children_map.setdefault(row["parent_id"], []).append(row["id"])

    collected: list[int] = []
    visited: set[int] = {root_page_id}
    queue: deque[int] = deque([root_page_id])
    while queue:
        current_id = queue.popleft()
        collected.append(current_id)
        for child_id in children_map.get(current_id, []):
            if child_id not in visited:
                visited.add(child_id)
                queue.append(child_id)
    return collected


@pages_bp.get("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def list_pages(workspace_id: int):
    pagination = _parse_pagination()
    if pagination is None:
        return json_error(
            400,
            "validation_error",
            "Invalid pagination parameters (1 <= limit <= 100, offset >= 0)",
        )
    limit, offset = pagination

    raw_parent = request.args.get("parent_id", "").strip()
    parent_filter = "all"
    parent_id_val: int | None = None
    if raw_parent:
        if raw_parent == "root":
            parent_filter = "root"
        else:
            try:
                parent_id_val = int(raw_parent)
            except ValueError:
                return json_error(400, "validation_error", "Invalid parent_id filter")
            parent_filter = str(parent_id_val)

    raw_trashed = request.args.get("trashed", "false").strip()
    trashed_val = _parse_bool_arg(raw_trashed)
    if trashed_val is None:
        return json_error(400, "validation_error", "trashed must be 'true' or 'false'")
    trashed_str = "true" if trashed_val else "false"

    raw_favorite = request.args.get("favorite", "").strip()
    favorite_val: bool | None = None
    favorite_filter = "all"
    if raw_favorite:
        favorite_val = _parse_bool_arg(raw_favorite)
        if favorite_val is None:
            return json_error(400, "validation_error", "favorite must be 'true' or 'false'")
        favorite_filter = "true" if favorite_val else "false"

    cache = get_cache()
    ver = cache.get_namespace_version(workspace_id)
    cache_key = (
        f"pages:v{ver}:ws:{workspace_id}:p:{parent_filter}:t:{trashed_str}"
        f":f:{favorite_filter}:l:{limit}:o:{offset}"
    )
    cached = cache.get_json(cache_key)
    if cached is not None:
        return jsonify({**cached, "cached": True})

    conditions = ["workspace_id = %s", "is_trashed = %s"]
    params: list[Any] = [workspace_id, trashed_val]

    if parent_filter == "root":
        conditions.append("parent_id IS NULL")
    elif parent_id_val is not None:
        conditions.append("parent_id = %s")
        params.append(parent_id_val)

    if favorite_val is not None:
        conditions.append("is_favorite = %s")
        params.append(favorite_val)

    where_clause = " AND ".join(conditions)
    db = get_db()
    count_row = db.fetch_one(
        f"SELECT COUNT(*) AS cnt FROM pages WHERE {where_clause}",
        tuple(params),
    )
    total = int(count_row["cnt"]) if count_row is not None else 0

    rows = db.fetch_all(
        f"""
        SELECT id, workspace_id, parent_id, title, icon, is_favorite, is_trashed,
               deleted_at, created_by, updated_by, created_at, updated_at
        FROM pages
        WHERE {where_clause}
        ORDER BY id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params + [limit, offset]),
    )
    payload = {
        "pages": [_serialize_page(row, include_blocks=False) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
    cache.set_json(cache_key, payload, ttl_seconds=30)
    return jsonify({**payload, "cached": False})


@pages_bp.post("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def create_page(workspace_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    if "title" in data and data["title"] is not None:
        if not isinstance(data["title"], str):
            return json_error(400, "validation_error", "Title must be a string")
        title = data["title"].strip()
        if not title or len(title) > 255:
            return json_error(
                400,
                "validation_error",
                "Title must be between 1 and 255 characters",
            )
    else:
        title = "Untitled"

    if "icon" in data and data["icon"] is not None:
        if not isinstance(data["icon"], str):
            return json_error(400, "validation_error", "Icon must be a string")
        icon = data["icon"].strip()
        if len(icon) > 32:
            return json_error(
                400,
                "validation_error",
                "Icon must be at most 32 characters",
            )
    else:
        icon = ""

    is_favorite = data.get("is_favorite", False)
    if not isinstance(is_favorite, bool):
        return json_error(400, "validation_error", "is_favorite must be a boolean")

    parent_id = data.get("parent_id")

    if "blocks" in data and data["blocks"] is not None:
        blocks_json, err = _validate_blocks(data["blocks"])
        if err is not None:
            return err
    else:
        blocks_json = "[]"

    db = get_db()
    user_id = g.current_user["id"]
    with db.transaction() as conn:
        parent_err = _validate_parent(db, workspace_id, None, parent_id, conn=conn)
        if parent_err is not None:
            return parent_err

        now = utc_now_iso()
        row = db.insert_returning(
            """
            INSERT INTO pages (
                workspace_id, parent_id, title, icon, content_blocks_json,
                created_by, updated_by, is_favorite, is_trashed, deleted_at,
                created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, workspace_id, parent_id, title, icon, content_blocks_json,
                      created_by, updated_by, is_favorite, is_trashed, deleted_at,
                      created_at, updated_at
            """,
            (
                workspace_id,
                parent_id,
                title,
                icon,
                blocks_json,
                user_id,
                user_id,
                is_favorite,
                False,
                None,
                now,
                now,
            ),
            conn=conn,
        )

    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"page": _serialize_page(row, include_blocks=True)}), 201


@pages_bp.get("/<int:page_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def get_page(workspace_id: int, page_id: int):
    db = get_db()
    row = db.fetch_one(
        """
        SELECT id, workspace_id, parent_id, title, icon, content_blocks_json,
               created_by, updated_by, is_favorite, is_trashed, deleted_at,
               created_at, updated_at
        FROM pages
        WHERE id = %s AND workspace_id = %s
        """,
        (page_id, workspace_id),
    )
    if row is None:
        return json_error(404, "not_found", "Page not found")

    child_rows = db.fetch_all(
        """
        SELECT id, workspace_id, parent_id, title, icon, is_favorite, is_trashed,
               deleted_at, created_by, updated_by, created_at, updated_at
        FROM pages
        WHERE workspace_id = %s AND parent_id = %s AND is_trashed = FALSE
        ORDER BY id ASC
        """,
        (workspace_id, page_id),
    )
    return jsonify(
        {
            "page": _serialize_page(row, include_blocks=True),
            "children": [_serialize_page(child, include_blocks=False) for child in child_rows],
        }
    )


@pages_bp.patch("/<int:page_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def update_page(workspace_id: int, page_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    db = get_db()
    cas_conflict = False
    updated: dict[str, Any] | None = None
    with db.transaction() as conn:
        existing = db.fetch_one(
            """
            SELECT id, workspace_id, parent_id, title, icon, content_blocks_json,
                   created_by, updated_by, is_favorite, is_trashed, deleted_at,
                   created_at, updated_at
            FROM pages
            WHERE id = %s AND workspace_id = %s
            """,
            (page_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Page not found")

        if bool(existing["is_trashed"]):
            return json_error(
                409,
                "conflict",
                "Cannot edit a trashed page; restore it first",
            )

        current_updated_at = format_timestamp(existing["updated_at"])
        has_expected_ts = (
            "expected_updated_at" in data and data["expected_updated_at"] is not None
        )
        if has_expected_ts:
            expected_raw = data["expected_updated_at"]
            if not isinstance(expected_raw, str):
                return json_error(
                    400,
                    "validation_error",
                    "expected_updated_at must be an ISO timestamp string",
                )
            expected_norm = format_timestamp(expected_raw)
            if expected_norm != current_updated_at:
                return json_error(
                    409,
                    "stale_revision",
                    "Page has been modified by another request",
                    details={"current_updated_at": current_updated_at},
                )

        if "title" in data:
            if not isinstance(data["title"], str):
                return json_error(400, "validation_error", "Title must be a string")
            title = data["title"].strip()
            if not title or len(title) > 255:
                return json_error(
                    400,
                    "validation_error",
                    "Title must be between 1 and 255 characters",
                )
        else:
            title = existing["title"]

        if "icon" in data:
            if data["icon"] is None:
                icon = ""
            elif isinstance(data["icon"], str):
                icon = data["icon"].strip()
                if len(icon) > 32:
                    return json_error(
                        400,
                        "validation_error",
                        "Icon must be at most 32 characters",
                    )
            else:
                return json_error(400, "validation_error", "Icon must be a string")
        else:
            icon = existing["icon"]

        if "is_favorite" in data:
            if not isinstance(data["is_favorite"], bool):
                return json_error(400, "validation_error", "is_favorite must be a boolean")
            is_favorite = data["is_favorite"]
        else:
            is_favorite = bool(existing["is_favorite"])

        if "parent_id" in data:
            parent_id = data["parent_id"]
            parent_err = _validate_parent(db, workspace_id, page_id, parent_id, conn=conn)
            if parent_err is not None:
                return parent_err
        else:
            parent_id = existing["parent_id"]

        if "blocks" in data:
            blocks_json, err = _validate_blocks(data["blocks"])
            if err is not None:
                return err
        else:
            blocks_json = existing["content_blocks_json"]

        updated_at = utc_now_iso(after=current_updated_at)
        user_id = g.current_user["id"]
        where_sql = "id = %s AND workspace_id = %s"
        update_params: list[Any] = [
            parent_id,
            title,
            icon,
            blocks_json,
            is_favorite,
            user_id,
            updated_at,
            page_id,
            workspace_id,
        ]
        if has_expected_ts:
            where_sql += " AND updated_at = %s"
            update_params.append(existing["updated_at"])

        updated_rows = db.execute(
            f"""
            UPDATE pages
            SET parent_id = %s,
                title = %s,
                icon = %s,
                content_blocks_json = %s,
                is_favorite = %s,
                updated_by = %s,
                updated_at = %s
            WHERE {where_sql}
            """,
            tuple(update_params),
            conn=conn,
        )
        if updated_rows == 0:
            cas_conflict = True
        else:
            updated = db.fetch_one(
                """
                SELECT id, workspace_id, parent_id, title, icon, content_blocks_json,
                       created_by, updated_by, is_favorite, is_trashed, deleted_at,
                       created_at, updated_at
                FROM pages
                WHERE id = %s AND workspace_id = %s
                """,
                (page_id, workspace_id),
                conn=conn,
            )

    if cas_conflict or updated is None:
        latest = db.fetch_one(
            "SELECT updated_at FROM pages WHERE id = %s AND workspace_id = %s",
            (page_id, workspace_id),
        )
        if latest is None:
            return json_error(404, "not_found", "Page not found")
        return json_error(
            409,
            "stale_revision",
            "Page has been modified by another request",
            details={"current_updated_at": format_timestamp(latest["updated_at"])},
        )

    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"page": _serialize_page(updated, include_blocks=True)})


@pages_bp.delete("/<int:page_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def delete_page(workspace_id: int, page_id: int):
    raw_permanent = request.args.get("permanent", "false").strip()
    permanent = _parse_bool_arg(raw_permanent)
    if permanent is None:
        return json_error(400, "validation_error", "permanent must be 'true' or 'false'")

    if permanent and g.workspace_role not in ("owner", "admin"):
        return json_error(
            403,
            "forbidden",
            "Admin or owner role is required for permanent deletion",
        )

    db = get_db()
    with db.transaction() as conn:
        existing = db.fetch_one(
            "SELECT id, updated_at FROM pages WHERE id = %s AND workspace_id = %s",
            (page_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Page not found")

        affected_ids = _collect_subtree_ids(db, workspace_id, page_id, conn=conn)
        placeholders = ", ".join(["%s"] * len(affected_ids))

        if permanent:
            db.execute(
                f"""
                DELETE FROM comments
                WHERE workspace_id = %s AND target_type = %s AND target_id IN ({placeholders})
                """,
                tuple([workspace_id, "page"] + affected_ids),
                conn=conn,
            )
            db.execute(
                f"""
                UPDATE tasks
                SET page_id = NULL
                WHERE workspace_id = %s AND page_id IN ({placeholders})
                """,
                tuple([workspace_id] + affected_ids),
                conn=conn,
            )
            for target_id in reversed(affected_ids):
                db.execute(
                    "DELETE FROM pages WHERE id = %s AND workspace_id = %s",
                    (target_id, workspace_id),
                    conn=conn,
                )
        else:
            now = utc_now_iso(after=format_timestamp(existing["updated_at"]))
            db.execute(
                f"""
                UPDATE pages
                SET is_trashed = %s,
                    deleted_at = %s,
                    updated_by = %s,
                    updated_at = %s
                WHERE workspace_id = %s AND id IN ({placeholders})
                """,
                tuple([True, now, g.current_user["id"], now, workspace_id] + affected_ids),
                conn=conn,
            )

    get_cache().bump_namespace_version(workspace_id)
    if permanent:
        return jsonify({"deleted": True, "id": page_id, "affected_ids": affected_ids})
    return jsonify({"trashed": True, "id": page_id, "affected_ids": affected_ids})


@pages_bp.post("/<int:page_id>/restore")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def restore_page(workspace_id: int, page_id: int):
    db = get_db()
    with db.transaction() as conn:
        existing = db.fetch_one(
            """
            SELECT id, parent_id, is_trashed, updated_at
            FROM pages
            WHERE id = %s AND workspace_id = %s
            """,
            (page_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Page not found")
        if not bool(existing["is_trashed"]):
            return json_error(409, "conflict", "Page is not in trash")

        parent_id = existing["parent_id"]
        if parent_id is not None:
            parent = db.fetch_one(
                "SELECT id, is_trashed FROM pages WHERE id = %s AND workspace_id = %s",
                (parent_id, workspace_id),
                conn=conn,
            )
            if parent is None or bool(parent["is_trashed"]):
                parent_id = None

        now = utc_now_iso(after=format_timestamp(existing["updated_at"]))
        db.execute(
            """
            UPDATE pages
            SET is_trashed = %s,
                deleted_at = NULL,
                parent_id = %s,
                updated_by = %s,
                updated_at = %s
            WHERE id = %s AND workspace_id = %s
            """,
            (False, parent_id, g.current_user["id"], now, page_id, workspace_id),
            conn=conn,
        )
        restored = db.fetch_one(
            """
            SELECT id, workspace_id, parent_id, title, icon, content_blocks_json,
                   created_by, updated_by, is_favorite, is_trashed, deleted_at,
                   created_at, updated_at
            FROM pages
            WHERE id = %s AND workspace_id = %s
            """,
            (page_id, workspace_id),
            conn=conn,
        )

    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"page": _serialize_page(restored, include_blocks=True)})
