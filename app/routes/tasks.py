from flask import Blueprint, g, jsonify, request

from app.auth import require_auth
from app.cache import get_cache
from app.db import get_db

tasks_bp = Blueprint("tasks", __name__, url_prefix="/api/tasks")

VALID_STATUSES = {"todo", "in_progress", "done"}
VALID_PRIORITIES = {"low", "medium", "high"}


def _serialize_task(row: dict) -> dict:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _invalidate_user_cache(user_id: int) -> None:
    cache = get_cache()
    cache.delete(f"tasks:stats:{user_id}")
    cache.delete(f"tasks:list:{user_id}:all:all")
    for status in VALID_STATUSES:
        cache.delete(f"tasks:list:{user_id}:{status}:all")
        for priority in VALID_PRIORITIES:
            cache.delete(f"tasks:list:{user_id}:{status}:{priority}")
    for priority in VALID_PRIORITIES:
        cache.delete(f"tasks:list:{user_id}:all:{priority}")


@tasks_bp.get("")
@require_auth
def list_tasks():
    user_id = g.current_user["id"]
    status = request.args.get("status", "").strip()
    priority = request.args.get("priority", "").strip()

    if status and status not in VALID_STATUSES:
        return jsonify({"error": f"Invalid status. Must be one of: {', '.join(sorted(VALID_STATUSES))}"}), 400
    if priority and priority not in VALID_PRIORITIES:
        return jsonify({"error": f"Invalid priority. Must be one of: {', '.join(sorted(VALID_PRIORITIES))}"}), 400

    cache_key = f"tasks:list:{user_id}:{status or 'all'}:{priority or 'all'}"
    cache = get_cache()
    cached = cache.get_json(cache_key)
    if cached is not None:
        return jsonify({"tasks": cached, "cached": True})

    conditions = ["user_id = %s"]
    params: list = [user_id]
    if status:
        conditions.append("status = %s")
        params.append(status)
    if priority:
        conditions.append("priority = %s")
        params.append(priority)

    where_clause = " AND ".join(conditions)
    rows = get_db().fetch_all(
        f"""
        SELECT id, user_id, title, description, status, priority, created_at, updated_at
        FROM tasks
        WHERE {where_clause}
        ORDER BY id DESC
        """,
        tuple(params),
    )
    tasks = [_serialize_task(row) for row in rows]
    cache.set_json(cache_key, tasks, ttl_seconds=30)
    return jsonify({"tasks": tasks, "cached": False})


@tasks_bp.get("/stats")
@require_auth
def task_stats():
    user_id = g.current_user["id"]
    cache_key = f"tasks:stats:{user_id}"
    cache = get_cache()
    cached = cache.get_json(cache_key)
    if cached is not None:
        return jsonify(cached)

    rows = get_db().fetch_all(
        "SELECT status, priority, COUNT(*) AS count FROM tasks WHERE user_id = %s GROUP BY status, priority",
        (user_id,),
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

    stats = {"total": total, "by_status": by_status, "by_priority": by_priority}
    cache.set_json(cache_key, stats, ttl_seconds=30)
    return jsonify(stats)


@tasks_bp.post("")
@require_auth
def create_task():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    status = (data.get("status") or "todo").strip()
    priority = (data.get("priority") or "medium").strip()

    if not title or len(title) > 200:
        return jsonify({"error": "Title is required and must be at most 200 characters"}), 400
    if status not in VALID_STATUSES:
        return jsonify({"error": f"Invalid status. Must be one of: {', '.join(sorted(VALID_STATUSES))}"}), 400
    if priority not in VALID_PRIORITIES:
        return jsonify({"error": f"Invalid priority. Must be one of: {', '.join(sorted(VALID_PRIORITIES))}"}), 400

    user_id = g.current_user["id"]
    row = get_db().insert_returning(
        """
        INSERT INTO tasks (user_id, title, description, status, priority)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, user_id, title, description, status, priority, created_at, updated_at
        """,
        (user_id, title, description, status, priority),
    )
    _invalidate_user_cache(user_id)
    return jsonify({"task": _serialize_task(row)}), 201


@tasks_bp.get("/<int:task_id>")
@require_auth
def get_task(task_id: int):
    row = get_db().fetch_one(
        "SELECT id, user_id, title, description, status, priority, created_at, updated_at FROM tasks WHERE id = %s AND user_id = %s",
        (task_id, g.current_user["id"]),
    )
    if row is None:
        return jsonify({"error": "Task not found"}), 404
    return jsonify({"task": _serialize_task(row)})


@tasks_bp.patch("/<int:task_id>")
@require_auth
def update_task(task_id: int):
    user_id = g.current_user["id"]
    db = get_db()
    existing = db.fetch_one(
        "SELECT id, user_id, title, description, status, priority FROM tasks WHERE id = %s AND user_id = %s",
        (task_id, user_id),
    )
    if existing is None:
        return jsonify({"error": "Task not found"}), 404

    data = request.get_json(silent=True) or {}
    title = existing["title"] if "title" not in data else (data.get("title") or "").strip()
    description = existing["description"] if "description" not in data else (data.get("description") or "").strip()
    status = existing["status"] if "status" not in data else (data.get("status") or "").strip()
    priority = existing["priority"] if "priority" not in data else (data.get("priority") or "").strip()

    if not title or len(title) > 200:
        return jsonify({"error": "Title must be between 1 and 200 characters"}), 400
    if status not in VALID_STATUSES:
        return jsonify({"error": f"Invalid status. Must be one of: {', '.join(sorted(VALID_STATUSES))}"}), 400
    if priority not in VALID_PRIORITIES:
        return jsonify({"error": f"Invalid priority. Must be one of: {', '.join(sorted(VALID_PRIORITIES))}"}), 400

    db.execute(
        """
        UPDATE tasks
        SET title = %s, description = %s, status = %s, priority = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND user_id = %s
        """,
        (title, description, status, priority, task_id, user_id),
    )
    updated = db.fetch_one(
        "SELECT id, user_id, title, description, status, priority, created_at, updated_at FROM tasks WHERE id = %s AND user_id = %s",
        (task_id, user_id),
    )
    _invalidate_user_cache(user_id)
    return jsonify({"task": _serialize_task(updated)})


@tasks_bp.delete("/<int:task_id>")
@require_auth
def delete_task(task_id: int):
    user_id = g.current_user["id"]
    db = get_db()
    existing = db.fetch_one(
        "SELECT id FROM tasks WHERE id = %s AND user_id = %s",
        (task_id, user_id),
    )
    if existing is None:
        return jsonify({"error": "Task not found"}), 404

    db.execute("DELETE FROM tasks WHERE id = %s AND user_id = %s", (task_id, user_id))
    _invalidate_user_cache(user_id)
    return jsonify({"deleted": True, "id": task_id})
