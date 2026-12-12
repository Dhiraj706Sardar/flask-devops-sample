import datetime as dt
import re
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from flask import current_app

try:
    import psycopg
    from psycopg.rows import dict_row

    _DB_ERRORS: tuple[type[BaseException], ...] = (
        psycopg.Error,
        sqlite3.Error,
        OSError,
    )
except ImportError:  # pragma: no cover - optional when running sqlite-only
    psycopg = None
    dict_row = None
    _DB_ERRORS = (sqlite3.Error, OSError)


PG_ADVISORY_LOCK_ID = 706001


POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(80) UNIQUE NOT NULL,
    email VARCHAR(120) UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tasks (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'todo',
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'todo',
    priority TEXT NOT NULL DEFAULT 'medium',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


POSTGRES_MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS workspaces (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    slug VARCHAR(120) UNIQUE NOT NULL,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS workspace_members (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role VARCHAR(20) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, user_id)
);

CREATE TABLE IF NOT EXISTS pages (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    parent_id INTEGER NULL REFERENCES pages(id) ON DELETE CASCADE,
    title VARCHAR(255) NOT NULL DEFAULT 'Untitled',
    icon VARCHAR(32) NOT NULL DEFAULT '',
    content_blocks_json TEXT NOT NULL DEFAULT '[]',
    created_by INTEGER NOT NULL REFERENCES users(id),
    updated_by INTEGER NOT NULL REFERENCES users(id),
    is_favorite BOOLEAN NOT NULL DEFAULT FALSE,
    is_trashed BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMP NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS comments (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    target_type VARCHAR(20) NOT NULL,
    target_id INTEGER NOT NULL,
    parent_comment_id INTEGER NULL REFERENCES comments(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    is_resolved BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS workspace_id INTEGER NULL REFERENCES workspaces(id) ON DELETE CASCADE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS page_id INTEGER NULL REFERENCES pages(id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS assignee_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS created_by INTEGER NULL REFERENCES users(id);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS due_date DATE NULL;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS tags_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS is_trashed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP NULL;

CREATE INDEX IF NOT EXISTS idx_ws_members_user ON workspace_members(user_id);
CREATE INDEX IF NOT EXISTS idx_pages_ws_parent_trashed ON pages(workspace_id, parent_id, is_trashed);
CREATE INDEX IF NOT EXISTS idx_tasks_ws_status_trashed ON tasks(workspace_id, status, is_trashed);
CREATE INDEX IF NOT EXISTS idx_tasks_ws_due ON tasks(workspace_id, due_date);
CREATE INDEX IF NOT EXISTS idx_comments_target ON comments(workspace_id, target_type, target_id);
"""

SQLITE_MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    slug TEXT UNIQUE NOT NULL,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS workspace_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, user_id)
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    parent_id INTEGER NULL REFERENCES pages(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Untitled',
    icon TEXT NOT NULL DEFAULT '',
    content_blocks_json TEXT NOT NULL DEFAULT '[]',
    created_by INTEGER NOT NULL REFERENCES users(id),
    updated_by INTEGER NOT NULL REFERENCES users(id),
    is_favorite INTEGER NOT NULL DEFAULT 0,
    is_trashed INTEGER NOT NULL DEFAULT 0,
    deleted_at TIMESTAMP NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL,
    target_id INTEGER NOT NULL,
    parent_comment_id INTEGER NULL REFERENCES comments(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    is_resolved INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE tasks ADD COLUMN workspace_id INTEGER NULL REFERENCES workspaces(id) ON DELETE CASCADE;
ALTER TABLE tasks ADD COLUMN page_id INTEGER NULL REFERENCES pages(id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN assignee_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN created_by INTEGER NULL REFERENCES users(id);
ALTER TABLE tasks ADD COLUMN due_date TEXT NULL;
ALTER TABLE tasks ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN is_trashed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN deleted_at TIMESTAMP NULL;

CREATE INDEX IF NOT EXISTS idx_ws_members_user ON workspace_members(user_id);
CREATE INDEX IF NOT EXISTS idx_pages_ws_parent_trashed ON pages(workspace_id, parent_id, is_trashed);
CREATE INDEX IF NOT EXISTS idx_tasks_ws_status_trashed ON tasks(workspace_id, status, is_trashed);
CREATE INDEX IF NOT EXISTS idx_tasks_ws_due ON tasks(workspace_id, due_date);
CREATE INDEX IF NOT EXISTS idx_comments_target ON comments(workspace_id, target_type, target_id);
"""


def is_postgres(database_url: str) -> bool:
    return database_url.startswith(("postgres://", "postgresql://"))


def _sqlite_path(database_url: str) -> str:
    if database_url == "sqlite:///:memory:":
        return ":memory:"
    if database_url.startswith("sqlite:////"):
        return database_url.replace("sqlite:///", "", 1)
    if database_url.startswith("sqlite:///"):
        return database_url.replace("sqlite:///", "", 1)
    return database_url


def _split_sql_statements(sql: str) -> list[str]:
    return [stmt.strip() for stmt in sql.split(";") if stmt.strip()]


def slugify_workspace_name(name: str, fallback: str = "workspace") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    slug = slug[:90].rstrip("-")
    return slug or fallback


def format_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        normalized = f"{raw[:-1]}+00:00" if raw.endswith("Z") else raw
        try:
            parsed = dt.datetime.fromisoformat(normalized)
        except ValueError:
            return raw
    else:
        return str(value)

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    else:
        parsed = parsed.astimezone(dt.UTC)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_now_iso(after: str | None = None) -> str:
    now = dt.datetime.now(dt.UTC)
    if after is not None:
        after_norm = format_timestamp(after)
        if after_norm:
            try:
                after_dt = dt.datetime.fromisoformat(after_norm.replace("Z", "+00:00"))
                if now <= after_dt:
                    now = after_dt + dt.timedelta(microseconds=1)
            except ValueError:
                pass
    return now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def is_unique_violation(exc: BaseException) -> bool:
    if isinstance(exc, sqlite3.IntegrityError):
        return "unique" in str(exc).lower()
    if getattr(exc, "sqlstate", None) == "23505":
        return True
    if psycopg is not None and isinstance(exc, psycopg.errors.UniqueViolation):
        return True
    return False


def provision_personal_workspace(
    db: "Database",
    user_id: int,
    username: str,
    conn: Any = None,
) -> dict[str, Any]:
    user_slug = slugify_workspace_name(username, fallback="user")
    base_slug = f"personal-{user_slug}"[:90].rstrip("-")
    candidate = base_slug
    suffix = 2
    last_exc: BaseException | None = None

    for attempt in range(25):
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
        elif attempt < 5:
            candidate = f"{base_slug}-{suffix}"
            suffix += 1
        else:
            hex_base = base_slug[:80].rstrip("-") or "personal"
            candidate = f"{hex_base}-{secrets.token_hex(3)}"

        created_at = utc_now_iso()
        try:
            if conn is not None:
                with db.savepoint(conn, "sp_personal_ws"):
                    workspace = db.insert_returning(
                        """
                        INSERT INTO workspaces (name, slug, owner_id, created_at)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id, name, slug, owner_id, created_at
                        """,
                        ("Personal", candidate, user_id, created_at),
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
            else:
                with db.transaction() as active_conn:
                    workspace = db.insert_returning(
                        """
                        INSERT INTO workspaces (name, slug, owner_id, created_at)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id, name, slug, owner_id, created_at
                        """,
                        ("Personal", candidate, user_id, created_at),
                        conn=active_conn,
                    )
                    db.execute(
                        """
                        INSERT INTO workspace_members (workspace_id, user_id, role, created_at)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (workspace["id"], user_id, "owner", created_at),
                        conn=active_conn,
                    )
            return {
                "id": workspace["id"],
                "name": workspace["name"],
                "slug": workspace["slug"],
                "owner_id": workspace["owner_id"],
                "role": "owner",
                "created_at": format_timestamp(workspace["created_at"]),
            }
        except _DB_ERRORS as exc:
            if not is_unique_violation(exc):
                raise
            last_exc = exc

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Failed to provision personal workspace.")


def _backfill_legacy_workspaces(db: "Database", conn: Any) -> None:
    users_without_ws = db.fetch_all(
        """
        SELECT u.id, u.username
        FROM users u
        LEFT JOIN workspace_members wm ON wm.user_id = u.id
        WHERE wm.id IS NULL
        ORDER BY u.id ASC
        """,
        conn=conn,
    )
    for user in users_without_ws:
        provision_personal_workspace(db, user["id"], user["username"], conn=conn)

    orphan_owners = db.fetch_all(
        "SELECT DISTINCT user_id FROM tasks WHERE workspace_id IS NULL ORDER BY user_id ASC",
        conn=conn,
    )
    for row in orphan_owners:
        user_id = row["user_id"]
        ws = db.fetch_one(
            """
            SELECT id
            FROM workspaces
            WHERE owner_id = %s AND name = %s
            ORDER BY id ASC
            LIMIT 1
            """,
            (user_id, "Personal"),
            conn=conn,
        )
        if ws is None:
            ws = db.fetch_one(
                """
                SELECT id
                FROM workspaces
                WHERE owner_id = %s
                ORDER BY id ASC
                LIMIT 1
                """,
                (user_id,),
                conn=conn,
            )
        if ws is None:
            user = db.fetch_one(
                "SELECT id, username FROM users WHERE id = %s",
                (user_id,),
                conn=conn,
            )
            if user is not None:
                ws = provision_personal_workspace(db, user["id"], user["username"], conn=conn)
        if ws is not None:
            db.execute(
                """
                UPDATE tasks
                SET workspace_id = %s,
                    created_by = COALESCE(created_by, user_id)
                WHERE user_id = %s AND workspace_id IS NULL
                """,
                (ws["id"], user_id),
                conn=conn,
            )


MIGRATIONS: list[tuple[int, str, str, Callable[["Database", Any], None] | None]] = [
    (1, POSTGRES_SCHEMA, SQLITE_SCHEMA, None),
    (2, POSTGRES_MIGRATION_2, SQLITE_MIGRATION_2, _backfill_legacy_workspaces),
]


class Database:
    """Thin database adapter supporting PostgreSQL (production) and SQLite (dev/tests)."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        self.postgres = is_postgres(database_url)
        self._memory_conn = None
        if not self.postgres and _sqlite_path(database_url) == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
            self._memory_conn.execute("PRAGMA foreign_keys = ON")

    @contextmanager
    def connection(self):
        if self.postgres:
            if psycopg is None:
                raise RuntimeError("psycopg is required for PostgreSQL connections.")
            conn = psycopg.connect(self.database_url, row_factory=dict_row)
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
        elif self._memory_conn is not None:
            try:
                yield self._memory_conn
                self._memory_conn.commit()
            except BaseException:
                self._memory_conn.rollback()
                raise
        else:
            conn = sqlite3.connect(_sqlite_path(self.database_url))
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def transaction(self):
        with self.connection() as conn:
            yield conn

    @contextmanager
    def savepoint(self, conn: Any, name: str = "sp"):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"Invalid savepoint name: {name!r}")
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except BaseException:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
            finally:
                try:
                    conn.execute(f"RELEASE SAVEPOINT {name}")
                except _DB_ERRORS:
                    pass
            raise
        else:
            conn.execute(f"RELEASE SAVEPOINT {name}")

    def _adapt_sql(self, sql: str) -> str:
        return sql if self.postgres else sql.replace("%s", "?")

    def execute(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
        conn: Any = None,
    ) -> int:
        adapted = self._adapt_sql(sql)
        if conn is not None:
            cur = conn.execute(adapted, params)
            return int(cur.rowcount if cur.rowcount is not None else 0)
        with self.connection() as managed_conn:
            cur = managed_conn.execute(adapted, params)
            return int(cur.rowcount if cur.rowcount is not None else 0)

    def fetch_one(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
        conn: Any = None,
    ) -> dict[str, Any] | None:
        adapted = self._adapt_sql(sql)
        if conn is not None:
            cur = conn.execute(adapted, params)
            row = cur.fetchone()
            return dict(row) if row is not None else None
        with self.connection() as managed_conn:
            cur = managed_conn.execute(adapted, params)
            row = cur.fetchone()
            return dict(row) if row is not None else None

    def fetch_all(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
        conn: Any = None,
    ) -> list[dict[str, Any]]:
        adapted = self._adapt_sql(sql)
        if conn is not None:
            cur = conn.execute(adapted, params)
            return [dict(row) for row in cur.fetchall()]
        with self.connection() as managed_conn:
            cur = managed_conn.execute(adapted, params)
            return [dict(row) for row in cur.fetchall()]

    def insert_returning(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
        conn: Any = None,
    ) -> dict[str, Any]:
        """Insert a row and return the inserted record across Postgres and SQLite."""
        if self.postgres:
            row = self.fetch_one(sql, params, conn=conn)
            if row is None:
                raise RuntimeError("Insert did not return a row.")
            return row

        base_sql = re.split(r"\bRETURNING\b", sql, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        adapted = self._adapt_sql(base_sql)
        table = base_sql.split()[2]

        if conn is not None:
            cur = conn.execute(adapted, params)
            last_id = cur.lastrowid
            row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (last_id,)).fetchone()
            if row is None:
                raise RuntimeError("Insert did not return a row.")
            return dict(row)

        with self.connection() as managed_conn:
            cur = managed_conn.execute(adapted, params)
            last_id = cur.lastrowid
            row = managed_conn.execute(
                f"SELECT * FROM {table} WHERE id = ?",
                (last_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("Insert did not return a row.")
            return dict(row)

    def init_schema(self) -> None:
        if self.postgres:
            if psycopg is None:
                raise RuntimeError("psycopg is required for PostgreSQL connections.")
            conn = psycopg.connect(self.database_url, autocommit=True, row_factory=dict_row)
            try:
                conn.execute("SELECT pg_advisory_lock(%s)", (PG_ADVISORY_LOCK_ID,))
                try:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS schema_migrations (
                            version INTEGER PRIMARY KEY,
                            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                        """
                    )
                    rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
                    applied = {row["version"] for row in rows}
                    for version, pg_sql, _sqlite_sql, post_hook in MIGRATIONS:
                        if version in applied:
                            continue
                        with conn.transaction():
                            for stmt in _split_sql_statements(pg_sql):
                                conn.execute(stmt)
                            if post_hook is not None:
                                post_hook(self, conn)
                            conn.execute(
                                "INSERT INTO schema_migrations (version) VALUES (%s)",
                                (version,),
                            )
                finally:
                    try:
                        conn.execute(
                            "SELECT pg_advisory_unlock(%s)",
                            (PG_ADVISORY_LOCK_ID,),
                        )
                    except _DB_ERRORS:
                        pass
            finally:
                conn.close()
        else:
            with self.connection() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
                applied = {row["version"] for row in rows}
                for version, _pg_sql, sqlite_sql, post_hook in MIGRATIONS:
                    if version in applied:
                        continue
                    for stmt in _split_sql_statements(sqlite_sql):
                        conn.execute(stmt)
                    if post_hook is not None:
                        post_hook(self, conn)
                    conn.execute(
                        "INSERT INTO schema_migrations (version) VALUES (?)",
                        (version,),
                    )

    def ping(self) -> bool:
        try:
            self.fetch_one("SELECT 1 AS ok")
            return True
        except _DB_ERRORS:
            return False


def get_db() -> Database:
    return current_app.extensions["db"]
