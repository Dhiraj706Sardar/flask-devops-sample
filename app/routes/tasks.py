import datetime as dt
import json
import re
from typing import Any

from flask import Blueprint, current_app, g, jsonify, request

from app.auth import VALID_ROLES, require_auth, require_workspace_role
from app.cache import get_cache
from app.db import format_timestamp, get_db, utc_now_iso
from app.middleware import json_error, rate_limit

tasks_bp = Blueprint(
    "tasks",
    __name__,
    url_prefix="/api/workspaces/<int:workspace_id>/tasks",
)

VALID_STATUSES = {"todo", "in_progress", "done"}
VALID_PRIORITIES = {"low", "medium", "high"}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_TASK_COLUMNS = (
    "id, workspace_id, user_id, created_by, page_id, assignee_id, "
    "title, description, status, priority, due_date, tags_json, "
    "position, is_trashed, deleted_at, created_at, updated_at"
)


def _parse_tags_json(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return [str(item) for item in parsed] if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _format_due_date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    raw = str(value).strip()
    return raw[:10] if raw else None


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


def _serialize_task(row: dict[str, Any]) -> dict[str, Any]:
    deleted_at, retention_days, expires_at = _compute_trash_metadata(row)
    return {
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "user_id": row["user_id"],
        "created_by": row["created_by"],
        "page_id": row["page_id"],
        "assignee_id": row["assignee_id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "due_date": _format_due_date(row.get("due_date")),
        "tags": _parse_tags_json(row.get("tags_json")),
        "position": int(row["position"]) if row.get("position") is not None else 0,
        "is_trashed": bool(row["is_trashed"]),
        "deleted_at": deleted_at,
        "retention_days": retention_days,
        "expires_at": expires_at,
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


def _parse_due_date(value: Any) -> tuple[str | None, Any]:
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, json_error(
            400,
            "validation_error",
            "due_date must be a YYYY-MM-DD or ISO-8601 datetime string",
        )
    raw = value.strip()
    if not raw:
        return None, json_error(
            400,
            "validation_error",
            "due_date must be a valid YYYY-MM-DD or ISO-8601 datetime string",
        )
    if _DATE_RE.fullmatch(raw):
        try:
            return dt.date.fromisoformat(raw).isoformat(), None
        except ValueError:
            return None, json_error(400, "validation_error", "Invalid due_date")
    normalized = f"{raw[:-1]}+00:00" if raw.endswith("Z") else raw
    try:
        parsed_dt = dt.datetime.fromisoformat(normalized)
    except ValueError:
        return None, json_error(
            400,
            "validation_error",
            "due_date must be a valid YYYY-MM-DD or ISO-8601 datetime string",
        )
    if parsed_dt.tzinfo is not None:
        parsed_dt = parsed_dt.astimezone(dt.UTC)
    return parsed_dt.date().isoformat(), None


def _db_due_date(db: Any, date_str: str | None) -> Any:
    if date_str is None:
        return None
    return dt.date.fromisoformat(date_str) if db.postgres else date_str


def _validate_tags(value: Any) -> tuple[list[str] | None, Any]:
    if not isinstance(value, list):
        return None, json_error(400, "validation_error", "tags must be a list of strings")
    if len(value) > 10:
        return None, json_error(400, "validation_error", "At most 10 tags are allowed")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            return None, json_error(400, "validation_error", "Each tag must be a string")
        cleaned = item.strip().lower()
        if len(cleaned) < 1 or len(cleaned) > 32:
            return None, json_error(
                400,
                "validation_error",
                "Each tag must be between 1 and 32 characters",
            )
        normalized.append(cleaned)
    return normalized, None


def _validate_page_link(db: Any, workspace_id: int, page_id: Any, conn: Any = None):
    if page_id is None:
        return None
    if isinstance(page_id, bool) or not isinstance(page_id, int):
        return json_error(400, "validation_error", "page_id must be an integer or null")
    page = db.fetch_one(
        "SELECT id, is_trashed FROM pages WHERE id = %s AND workspace_id = %s",
        (page_id, workspace_id),
        conn=conn,
    )
    if page is None:
        return json_error(
            400,
            "page_not_in_workspace",
            "Page does not exist in this workspace",
        )
    if bool(page["is_trashed"]):
        return json_error(
            409,
            "conflict",
            "Cannot link a task to a trashed page",
        )
    return None


def _validate_assignee(db: Any, workspace_id: int, assignee_id: Any, conn: Any = None):
    if assignee_id is None:
        return None
    if isinstance(assignee_id, bool) or not isinstance(assignee_id, int):
        return json_error(400, "validation_error", "assignee_id must be an integer or null")
    member = db.fetch_one(
        "SELECT id FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
        (workspace_id, assignee_id),
        conn=conn,
    )
    if member is None:
        return json_error(
            400,
            "assignee_not_workspace_member",
            "Assignee must be a member of this workspace",
        )
    return None


@tasks_bp.get("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def list_tasks(workspace_id: int):
    pagination = _parse_pagination()
    if pagination is None:
        return json_error(
            400,
            "validation_error",
            "Invalid pagination parameters (1 <= limit <= 100, offset >= 0)",
        )
    limit, offset = pagination

    status = request.args.get("status", "").strip()
    priority = request.args.get("priority", "").strip()
    raw_assignee = request.args.get("assignee_id", "").strip()
    raw_page = request.args.get("page_id", "").strip()
    tag = request.args.get("tag", "").strip().lower()
    raw_due_from = request.args.get("due_from", "").strip()
    raw_due_to = request.args.get("due_to", "").strip()
    raw_trashed = request.args.get("trashed", "false").strip()

    if status and status not in VALID_STATUSES:
        return json_error(
            400,
            "validation_error",
            f"Invalid status. Must be one of: {', '.join(sorted(VALID_STATUSES))}",
        )
    if priority and priority not in VALID_PRIORITIES:
        return json_error(
            400,
            "validation_error",
            f"Invalid priority. Must be one of: {', '.join(sorted(VALID_PRIORITIES))}",
        )

    assignee_id: int | None = None
    if raw_assignee:
        try:
            assignee_id = int(raw_assignee)
        except ValueError:
            return json_error(400, "validation_error", "Invalid assignee_id filter")

    page_id: int | None = None
    if raw_page:
        try:
            page_id = int(raw_page)
        except ValueError:
            return json_error(400, "validation_error", "Invalid page_id filter")

    due_from: str | None = None
    if raw_due_from:
        due_from, err = _parse_due_date(raw_due_from)
        if err is not None:
            return err

    due_to: str | None = None
    if raw_due_to:
        due_to, err = _parse_due_date(raw_due_to)
        if err is not None:
            return err

    trashed_val = _parse_bool_arg(raw_trashed)
    if trashed_val is None:
        return json_error(400, "validation_error", "trashed must be 'true' or 'false'")
    trashed_str = "true" if trashed_val else "false"

    cache = get_cache()
    ver = cache.get_namespace_version(workspace_id)
    cache_key = (
        f"tasks:v{ver}:ws:{workspace_id}"
        f":s:{status or 'all'}"
        f":p:{priority or 'all'}"
        f":a:{assignee_id if assignee_id is not None else 'all'}"
        f":pg:{page_id if page_id is not None else 'all'}"
        f":tg:{tag or 'all'}"
        f":df:{due_from or 'all'}"
        f":dt:{due_to or 'all'}"
        f":tr:{trashed_str}"
        f":l:{limit}:o:{offset}"
    )
    cached = cache.get_json(cache_key)
    if cached is not None:
        return jsonify({**cached, "cached": True})

    db = get_db()
    conditions = ["workspace_id = %s", "is_trashed = %s"]
    params: list[Any] = [workspace_id, trashed_val]

    if status:
        conditions.append("status = %s")
        params.append(status)
    if priority:
        conditions.append("priority = %s")
        params.append(priority)
    if assignee_id is not None:
        conditions.append("assignee_id = %s")
        params.append(assignee_id)
    if page_id is not None:
        conditions.append("page_id = %s")
        params.append(page_id)
    if due_from is not None:
        conditions.append("due_date IS NOT NULL AND due_date >= %s")
        params.append(_db_due_date(db, due_from))
    if due_to is not None:
        conditions.append("due_date IS NOT NULL AND due_date <= %s")
        params.append(_db_due_date(db, due_to))

    where_clause = " AND ".join(conditions)

    if tag:
        all_rows = db.fetch_all(
            f"""
            SELECT {_TASK_COLUMNS}
            FROM tasks
            WHERE {where_clause}
            ORDER BY position ASC, id DESC
            """,
            tuple(params),
        )
        matched = [
            row
            for row in all_rows
            if tag in _parse_tags_json(row.get("tags_json"))
        ]
        total = len(matched)
        sliced = matched[offset : offset + limit]
        tasks = [_serialize_task(row) for row in sliced]
    else:
        count_row = db.fetch_one(
            f"SELECT COUNT(*) AS cnt FROM tasks WHERE {where_clause}",
            tuple(params),
        )
        total = int(count_row["cnt"]) if count_row is not None else 0
        rows = db.fetch_all(
            f"""
            SELECT {_TASK_COLUMNS}
            FROM tasks
            WHERE {where_clause}
            ORDER BY position ASC, id DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        )
        tasks = [_serialize_task(row) for row in rows]

    payload = {
        "tasks": tasks,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
    cache.set_json(cache_key, payload, ttl_seconds=30)
    return jsonify({**payload, "cached": False})


@tasks_bp.get("/stats")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def task_stats(workspace_id: int):
    cache = get_cache()
    ver = cache.get_namespace_version(workspace_id)
    cache_key = f"tasks:v{ver}:ws:{workspace_id}:stats"
    cached = cache.get_json(cache_key)
    if cached is not None:
        return jsonify(cached)

    db = get_db()
    rows = db.fetch_all(
        """
        SELECT status, priority, COUNT(*) AS count
        FROM tasks
        WHERE workspace_id = %s AND is_trashed = FALSE
        GROUP BY status, priority
        """,
        (workspace_id,),
    )
    by_status = {s: 0 for s in sorted(VALID_STATUSES)}
    by_priority = {p: 0 for p in sorted(VALID_PRIORITIES)}
    total = 0

    for row in rows:
        count = int(row["count"])
        total += count
        if row["status"] in by_status:
            by_status[row["status"]] += count
        if row["priority"] in by_priority:
            by_priority[row["priority"]] += count

    today_utc = dt.datetime.now(dt.UTC).date().isoformat()
    overdue_row = db.fetch_one(
        """
        SELECT COUNT(*) AS cnt
        FROM tasks
        WHERE workspace_id = %s
          AND is_trashed = FALSE
          AND due_date IS NOT NULL
          AND due_date < %s
          AND status != %s
        """,
        (workspace_id, _db_due_date(db, today_utc), "done"),
    )
    overdue = int(overdue_row["cnt"]) if overdue_row is not None else 0

    stats = {
        "total": total,
        "by_status": by_status,
        "by_priority": by_priority,
        "overdue": overdue,
    }
    cache.set_json(cache_key, stats, ttl_seconds=30)
    return jsonify(stats)


@tasks_bp.post("")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def create_task(workspace_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    raw_title = data.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    if not title or len(title) > 200:
        return json_error(
            400,
            "validation_error",
            "Title is required and must be at most 200 characters",
        )

    raw_description = data.get("description", "")
    if raw_description is None:
        description = ""
    elif isinstance(raw_description, str):
        description = raw_description.strip()
    else:
        return json_error(400, "validation_error", "Description must be a string")

    raw_status = data.get("status", "todo")
    status = raw_status.strip() if isinstance(raw_status, str) else ""
    if status not in VALID_STATUSES:
        return json_error(
            400,
            "validation_error",
            f"Invalid status. Must be one of: {', '.join(sorted(VALID_STATUSES))}",
        )

    raw_priority = data.get("priority", "medium")
    priority = raw_priority.strip() if isinstance(raw_priority, str) else ""
    if priority not in VALID_PRIORITIES:
        return json_error(
            400,
            "validation_error",
            f"Invalid priority. Must be one of: {', '.join(sorted(VALID_PRIORITIES))}",
        )

    due_date_str, err = _parse_due_date(data.get("due_date"))
    if err is not None:
        return err

    if "tags" in data and data["tags"] is not None:
        tags, err = _validate_tags(data["tags"])
        if err is not None:
            return err
    else:
        tags = []

    raw_position = data.get("position", 0)
    if isinstance(raw_position, bool) or not isinstance(raw_position, int) or raw_position < 0:
        return json_error(
            400,
            "validation_error",
            "position must be a non-negative integer",
        )

    page_id = data.get("page_id")
    assignee_id = data.get("assignee_id")

    db = get_db()
    user_id = g.current_user["id"]
    with db.transaction() as conn:
        page_err = _validate_page_link(db, workspace_id, page_id, conn=conn)
        if page_err is not None:
            return page_err

        assignee_err = _validate_assignee(db, workspace_id, assignee_id, conn=conn)
        if assignee_err is not None:
            return assignee_err

        now = utc_now_iso()
        row = db.insert_returning(
            f"""
            INSERT INTO tasks (
                workspace_id, user_id, created_by, page_id, assignee_id,
                title, description, status, priority, due_date, tags_json,
                position, is_trashed, deleted_at, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {_TASK_COLUMNS}
            """,
            (
                workspace_id,
                user_id,
                user_id,
                page_id,
                assignee_id,
                title,
                description,
                status,
                priority,
                _db_due_date(db, due_date_str),
                json.dumps(tags),
                raw_position,
                False,
                None,
                now,
                now,
            ),
            conn=conn,
        )

    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"task": _serialize_task(row)}), 201


@tasks_bp.get("/<int:task_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role(*VALID_ROLES)
def get_task(workspace_id: int, task_id: int):
    row = get_db().fetch_one(
        f"SELECT {_TASK_COLUMNS} FROM tasks WHERE id = %s AND workspace_id = %s",
        (task_id, workspace_id),
    )
    if row is None:
        return json_error(404, "not_found", "Task not found")
    return jsonify({"task": _serialize_task(row)})


@tasks_bp.patch("/<int:task_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def update_task(workspace_id: int, task_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    db = get_db()
    cas_conflict = False
    updated: dict[str, Any] | None = None
    with db.transaction() as conn:
        existing = db.fetch_one(
            f"SELECT {_TASK_COLUMNS} FROM tasks WHERE id = %s AND workspace_id = %s",
            (task_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Task not found")

        if bool(existing["is_trashed"]):
            return json_error(
                409,
                "conflict",
                "Cannot edit a trashed task; restore it first",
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
            if format_timestamp(expected_raw) != current_updated_at:
                return json_error(
                    409,
                    "stale_revision",
                    "Task has been modified by another request",
                    details={"current_updated_at": current_updated_at},
                )

        if "title" in data:
            raw_title = data["title"]
            title = raw_title.strip() if isinstance(raw_title, str) else ""
            if not title or len(title) > 200:
                return json_error(
                    400,
                    "validation_error",
                    "Title must be between 1 and 200 characters",
                )
        else:
            title = existing["title"]

        if "description" in data:
            if data["description"] is None:
                description = ""
            elif isinstance(data["description"], str):
                description = data["description"].strip()
            else:
                return json_error(400, "validation_error", "Description must be a string")
        else:
            description = existing["description"]

        if "status" in data:
            raw_status = data["status"]
            status = raw_status.strip() if isinstance(raw_status, str) else ""
            if status not in VALID_STATUSES:
                return json_error(
                    400,
                    "validation_error",
                    f"Invalid status. Must be one of: {', '.join(sorted(VALID_STATUSES))}",
                )
        else:
            status = existing["status"]

        if "priority" in data:
            raw_priority = data["priority"]
            priority = raw_priority.strip() if isinstance(raw_priority, str) else ""
            if priority not in VALID_PRIORITIES:
                return json_error(
                    400,
                    "validation_error",
                    f"Invalid priority. Must be one of: {', '.join(sorted(VALID_PRIORITIES))}",
                )
        else:
            priority = existing["priority"]

        if "page_id" in data:
            page_id = data["page_id"]
            page_err = _validate_page_link(db, workspace_id, page_id, conn=conn)
            if page_err is not None:
                return page_err
        else:
            page_id = existing["page_id"]

        if "assignee_id" in data:
            assignee_id = data["assignee_id"]
            assignee_err = _validate_assignee(db, workspace_id, assignee_id, conn=conn)
            if assignee_err is not None:
                return assignee_err
        else:
            assignee_id = existing["assignee_id"]

        if "due_date" in data:
            due_date_str, err = _parse_due_date(data["due_date"])
            if err is not None:
                return err
            due_date_db = _db_due_date(db, due_date_str)
        else:
            due_date_db = _db_due_date(db, _format_due_date(existing.get("due_date")))

        if "tags" in data:
            tags, err = _validate_tags(data["tags"])
            if err is not None:
                return err
            tags_json = json.dumps(tags)
        else:
            tags_json = existing["tags_json"]

        if "position" in data:
            pos = data["position"]
            if isinstance(pos, bool) or not isinstance(pos, int) or pos < 0:
                return json_error(
                    400,
                    "validation_error",
                    "position must be a non-negative integer",
                )
            position = pos
        else:
            position = int(existing["position"]) if existing.get("position") is not None else 0

        updated_at = utc_now_iso(after=current_updated_at)
        where_sql = "id = %s AND workspace_id = %s"
        update_params: list[Any] = [
            page_id,
            assignee_id,
            title,
            description,
            status,
            priority,
            due_date_db,
            tags_json,
            position,
            updated_at,
            task_id,
            workspace_id,
        ]
        if has_expected_ts:
            where_sql += " AND updated_at = %s"
            update_params.append(existing["updated_at"])

        updated_rows = db.execute(
            f"""
            UPDATE tasks
            SET page_id = %s,
                assignee_id = %s,
                title = %s,
                description = %s,
                status = %s,
                priority = %s,
                due_date = %s,
                tags_json = %s,
                position = %s,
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
                f"SELECT {_TASK_COLUMNS} FROM tasks WHERE id = %s AND workspace_id = %s",
                (task_id, workspace_id),
                conn=conn,
            )

    if cas_conflict or updated is None:
        latest = db.fetch_one(
            "SELECT updated_at FROM tasks WHERE id = %s AND workspace_id = %s",
            (task_id, workspace_id),
        )
        if latest is None:
            return json_error(404, "not_found", "Task not found")
        return json_error(
            409,
            "stale_revision",
            "Task has been modified by another request",
            details={"current_updated_at": format_timestamp(latest["updated_at"])},
        )

    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"task": _serialize_task(updated)})


@tasks_bp.delete("/<int:task_id>")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def delete_task(workspace_id: int, task_id: int):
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
            "SELECT id, updated_at FROM tasks WHERE id = %s AND workspace_id = %s",
            (task_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Task not found")

        if permanent:
            db.execute(
                """
                DELETE FROM comments
                WHERE workspace_id = %s AND target_type = %s AND target_id = %s
                """,
                (workspace_id, "task", task_id),
                conn=conn,
            )
            db.execute(
                "DELETE FROM tasks WHERE id = %s AND workspace_id = %s",
                (task_id, workspace_id),
                conn=conn,
            )
        else:
            now = utc_now_iso(after=format_timestamp(existing["updated_at"]))
            db.execute(
                """
                UPDATE tasks
                SET is_trashed = %s,
                    deleted_at = %s,
                    updated_at = %s
                WHERE id = %s AND workspace_id = %s
                """,
                (True, now, now, task_id, workspace_id),
                conn=conn,
            )

    get_cache().bump_namespace_version(workspace_id)
    if permanent:
        return jsonify({"deleted": True, "id": task_id})
    return jsonify({"trashed": True, "id": task_id})


@tasks_bp.post("/<int:task_id>/restore")
@require_auth
@rate_limit("RATE_LIMIT_API_PER_MIN", "api")
@require_workspace_role("owner", "admin", "editor")
def restore_task(workspace_id: int, task_id: int):
    db = get_db()
    with db.transaction() as conn:
        existing = db.fetch_one(
            f"SELECT {_TASK_COLUMNS} FROM tasks WHERE id = %s AND workspace_id = %s",
            (task_id, workspace_id),
            conn=conn,
        )
        if existing is None:
            return json_error(404, "not_found", "Task not found")
        if not bool(existing["is_trashed"]):
            return json_error(409, "conflict", "Task is not in trash")

        now = utc_now_iso(after=format_timestamp(existing["updated_at"]))
        db.execute(
            """
            UPDATE tasks
            SET is_trashed = %s,
                deleted_at = NULL,
                updated_at = %s
            WHERE id = %s AND workspace_id = %s
            """,
            (False, now, task_id, workspace_id),
            conn=conn,
        )
        restored = db.fetch_one(
            f"SELECT {_TASK_COLUMNS} FROM tasks WHERE id = %s AND workspace_id = %s",
            (task_id, workspace_id),
            conn=conn,
        )

    get_cache().bump_namespace_version(workspace_id)
    return jsonify({"task": _serialize_task(restored)})
