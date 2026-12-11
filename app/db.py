import sqlite3
from contextlib import contextmanager
from typing import Any

from flask import current_app

try:
    import psycopg
    from psycopg.rows import dict_row
    _DB_ERRORS: tuple[type[BaseException], ...] = (psycopg.Error, sqlite3.Error, OSError)
except ImportError:  # pragma: no cover - optional when running sqlite-only
    psycopg = None
    dict_row = None
    _DB_ERRORS = (sqlite3.Error, OSError)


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
            except _DB_ERRORS:
                conn.rollback()
                raise
            finally:
                conn.close()
        elif self._memory_conn is not None:
            try:
                yield self._memory_conn
                self._memory_conn.commit()
            except _DB_ERRORS:
                self._memory_conn.rollback()
                raise
        else:
            conn = sqlite3.connect(_sqlite_path(self.database_url))
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                yield conn
                conn.commit()
            except _DB_ERRORS:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _adapt_sql(self, sql: str) -> str:
        return sql if self.postgres else sql.replace("%s", "?")

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        adapted = self._adapt_sql(sql)
        with self.connection() as conn:
            conn.execute(adapted, params)

    def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        adapted = self._adapt_sql(sql)
        with self.connection() as conn:
            cur = conn.execute(adapted, params)
            row = cur.fetchone()
            return dict(row) if row is not None else None

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        adapted = self._adapt_sql(sql)
        with self.connection() as conn:
            cur = conn.execute(adapted, params)
            return [dict(row) for row in cur.fetchall()]

    def insert_returning(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any]:
        """Insert a row and return the inserted record across Postgres and SQLite."""
        if self.postgres:
            row = self.fetch_one(sql, params)
            if row is None:
                raise RuntimeError("Insert did not return a row.")
            return row

        base_sql = sql.split("RETURNING")[0].strip()
        adapted = self._adapt_sql(base_sql)
        with self.connection() as conn:
            cur = conn.execute(adapted, params)
            last_id = cur.lastrowid
            table = base_sql.split()[2]
            row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (last_id,)).fetchone()
            return dict(row)

    def init_schema(self) -> None:
        if self.postgres:
            with self.connection() as conn:
                for stmt in POSTGRES_SCHEMA.strip().split(";"):
                    if stmt.strip():
                        conn.execute(stmt)
        else:
            with self.connection() as conn:
                conn.executescript(SQLITE_SCHEMA)

    def ping(self) -> bool:
        try:
            self.fetch_one("SELECT 1 AS ok")
            return True
        except _DB_ERRORS:
            return False


def get_db() -> Database:
    return current_app.extensions["db"]
