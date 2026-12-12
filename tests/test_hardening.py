import os
import threading
import unittest
import uuid
from contextlib import contextmanager
from unittest import mock

from app import create_app
from app.cache import CacheClient
from app.config import validate_config
from app.db import (
    PG_ADVISORY_LOCK_ID,
    SQLITE_SCHEMA,
    Database,
    _backfill_legacy_workspaces,
    _split_sql_statements,
)


class _FakePgCursor:
    def __init__(self, rows=None):
        self._rows = rows or []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _FakePgConn:
    def __init__(self, fail_on_sql_substring: str | None = None):
        self.events: list[tuple[str, tuple]] = []
        self.closed = False
        self.in_tx = False
        self.fail_on_sql_substring = fail_on_sql_substring

    def execute(self, sql: str, params: tuple = ()):
        normalized = " ".join(sql.split())
        self.events.append((normalized, params))
        if self.fail_on_sql_substring and self.fail_on_sql_substring in normalized:
            raise RuntimeError("simulated migration failure")
        return _FakePgCursor([])

    @contextmanager
    def transaction(self):
        self.in_tx = True
        self.events.append(("BEGIN_TX", ()))
        try:
            yield self
            self.events.append(("COMMIT_TX", ()))
        except BaseException:
            self.events.append(("ROLLBACK_TX", ()))
            raise
        finally:
            self.in_tx = False

    def close(self):
        self.closed = True
        self.events.append(("CLOSE", ()))


class ProductionConfigGuardTestCase(unittest.TestCase):
    """Verify JWT_SECRET production guardrails in Config and create_app."""

    def test_production_rejects_missing_or_placeholder_jwt_secret(self):
        base_env = {k: v for k, v in os.environ.items() if k != "JWT_SECRET"}
        with mock.patch.dict(os.environ, base_env, clear=True):
            with self.assertRaises(RuntimeError):
                create_app(
                    {
                        "APP_ENV": "production",
                        "TESTING": False,
                        "DATABASE_URL": "sqlite:///:memory:",
                        "SKIP_DB_INIT": True,
                    }
                )

            invalid_secrets = [
                "",
                "   ",
                "change-me",
                "change-me-jwt-secret-in-prod",
                "Change-Me-Case-Insensitive",
            ]
            for bad_secret in invalid_secrets:
                with self.subTest(bad_secret=bad_secret), self.assertRaises(RuntimeError):
                        create_app(
                            {
                                "APP_ENV": "production",
                                "TESTING": False,
                                "JWT_SECRET": bad_secret,
                                "DATABASE_URL": "sqlite:///:memory:",
                                "SKIP_DB_INIT": True,
                            }
                        )

    def test_production_accepts_explicit_strong_secret_or_testing_mode(self):
        base_env = {k: v for k, v in os.environ.items() if k != "JWT_SECRET"}
        with mock.patch.dict(os.environ, base_env, clear=True):
            prod_app = create_app(
                {
                    "APP_ENV": "production",
                    "TESTING": False,
                    "JWT_SECRET": "a-strong-explicit-production-secret-key-32b",
                    "DATABASE_URL": "sqlite:///:memory:",
                    "SKIP_DB_INIT": True,
                }
            )
            self.assertEqual(prod_app.config["APP_ENV"], "production")

            test_app = create_app(
                {
                    "APP_ENV": "production",
                    "TESTING": True,
                    "DATABASE_URL": "sqlite:///:memory:",
                    "SKIP_DB_INIT": True,
                }
            )
            self.assertTrue(test_app.config["TESTING"])

    def test_validate_config_direct_checks(self):
        with self.assertRaises(RuntimeError):
            validate_config(
                {"APP_ENV": "production", "TESTING": False, "JWT_SECRET": "strong"},
                jwt_explicit=False,
            )
        validate_config(
            {"APP_ENV": "development", "TESTING": False, "JWT_SECRET": "change-me"},
            jwt_explicit=False,
        )


class RequestCorrelationAndErrorEnvelopeTestCase(unittest.TestCase):
    """Verify X-Request-ID propagation and standardized JSON error envelopes."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "PROPAGATE_EXCEPTIONS": False,
                "DATABASE_URL": "sqlite:///:memory:",
                "REDIS_URL": "",
                "JWT_SECRET": "test-secret-key-at-least-32-bytes-long",
            }
        )

        @self.app.get("/api/_test_boom")
        def _boom():
            raise RuntimeError("sensitive internal connection string leak")

        self.client = self.app.test_client()

    def _register(self, username: str, email: str):
        resp = self.client.post(
            "/api/auth/register",
            json={"username": username, "email": email, "password": "secret123"},
        )
        self.assertEqual(resp.status_code, 201)
        return resp.get_json()

    def test_request_id_generation_echo_and_sanitization(self):
        generated = self.client.get("/health")
        self.assertEqual(generated.status_code, 200)
        gen_id = generated.headers.get("X-Request-ID")
        self.assertIsNotNone(gen_id)
        parsed = uuid.UUID(gen_id)
        self.assertEqual(parsed.version, 4)

        valid_id = "trace-req_01-ABC"
        echoed = self.client.get("/health", headers={"X-Request-ID": valid_id})
        self.assertEqual(echoed.status_code, 200)
        self.assertEqual(echoed.headers.get("X-Request-ID"), valid_id)

        for invalid_id in ("bad id with spaces", "bad/slash", "x" * 65):
            with self.subTest(invalid_id=invalid_id):
                replaced = self.client.get("/health", headers={"X-Request-ID": invalid_id})
                self.assertEqual(replaced.status_code, 200)
                new_id = replaced.headers.get("X-Request-ID")
                self.assertNotEqual(new_id, invalid_id)
                self.assertEqual(uuid.UUID(new_id).version, 4)

    def test_json_error_envelopes_across_status_codes(self):
        alice = self._register("alice", "alice@example.com")
        bob = self._register("bob", "bob@example.com")
        alice_ws_id = alice["default_workspace"]["id"]
        bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

        cases = [
            (
                "400",
                "POST",
                "/api/auth/register",
                {"json": {"username": "x", "email": "bad", "password": "12"}},
                400,
                "validation_error",
            ),
            (
                "401",
                "GET",
                "/api/auth/me",
                {},
                401,
                "unauthorized",
            ),
            (
                "403",
                "GET",
                f"/api/workspaces/{alice_ws_id}",
                {"headers": bob_headers},
                403,
                "forbidden",
            ),
            (
                "404",
                "GET",
                "/api/does-not-exist",
                {},
                404,
                "not_found",
            ),
            (
                "405",
                "DELETE",
                "/health",
                {},
                405,
                "method_not_allowed",
            ),
            (
                "500",
                "GET",
                "/api/_test_boom",
                {},
                500,
                "internal_error",
            ),
        ]

        for label, method, path, kwargs, expected_status, expected_code in cases:
            with self.subTest(case=label):
                req_id = f"req-{label}-check"
                headers = dict(kwargs.pop("headers", {}))
                headers["X-Request-ID"] = req_id
                resp = self.client.open(path, method=method, headers=headers, **kwargs)
                self.assertEqual(resp.status_code, expected_status)
                self.assertEqual(resp.mimetype, "application/json")
                self.assertEqual(resp.headers.get("X-Request-ID"), req_id)

                payload = resp.get_json()
                self.assertIn("error", payload)
                err = payload["error"]
                self.assertEqual(err["code"], expected_code)
                self.assertIsInstance(err["message"], str)
                self.assertTrue(err["message"])
                self.assertEqual(err["request_id"], req_id)

                if expected_status == 500:
                    self.assertEqual(err["message"], "Internal server error")
                    raw_body = resp.get_data(as_text=True)
                    self.assertNotIn("Traceback", raw_body)
                    self.assertNotIn("RuntimeError", raw_body)
                    self.assertNotIn("sensitive internal connection string leak", raw_body)


class CacheClientHardeningTestCase(unittest.TestCase):
    """Verify CacheClient.incr TTL expiry reset, thread safety, and namespace versioning."""

    def test_incr_ttl_expiry_reset_and_fixed_window(self):
        cache = CacheClient("")
        fake_now = 1000.0

        with mock.patch("app.cache.time.time", side_effect=lambda: fake_now):
            self.assertEqual(cache.incr("rl:test", ttl_seconds=60), 1)
            fake_now = 1030.0
            self.assertEqual(cache.incr("rl:test", ttl_seconds=60), 2)
            # Still inside original [1000, 1060] fixed window even at 1059
            fake_now = 1059.0
            self.assertEqual(cache.incr("rl:test", ttl_seconds=60), 3)
            # Past original expiry -> resets back to 1
            fake_now = 1061.0
            self.assertEqual(cache.incr("rl:test", ttl_seconds=60), 1)

    def test_incr_concurrent_thread_safety(self):
        cache = CacheClient("")
        num_threads = 10
        per_thread = 50
        barrier = threading.Barrier(num_threads)
        observed: list[int] = []
        obs_lock = threading.Lock()
        errors: list[BaseException] = []

        def worker():
            try:
                barrier.wait(timeout=5)
                local_vals = [
                    cache.incr("concurrent:counter", ttl_seconds=60)
                    for _ in range(per_thread)
                ]
                with obs_lock:
                    observed.extend(local_vals)
            except (RuntimeError, threading.BrokenBarrierError, ValueError) as exc:  # pragma: no cover - failure capture
                with obs_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertEqual(len(observed), num_threads * per_thread)
        self.assertEqual(sorted(observed), list(range(1, num_threads * per_thread + 1)))
        self.assertEqual(cache.get("concurrent:counter"), str(num_threads * per_thread))

    def test_namespace_version_helpers(self):
        cache = CacheClient("")
        self.assertEqual(cache.get_namespace_version(42), 0)

        cache.set("ws_cache_ver:99", "not-an-int", ttl_seconds=60)
        self.assertEqual(cache.get_namespace_version(99), 0)

        self.assertEqual(cache.bump_namespace_version(42), 1)
        self.assertEqual(cache.get_namespace_version(42), 1)
        self.assertEqual(cache.bump_namespace_version(42), 2)
        self.assertEqual(cache.get_namespace_version(42), 2)


class DatabaseMigrationHardeningTestCase(unittest.TestCase):
    """Verify init_schema idempotency, Migration 1->2 backfill, and PG advisory lock sequence."""

    def test_init_schema_double_run_idempotent_on_sqlite(self):
        db = Database("sqlite:///:memory:")
        db.init_schema()
        db.init_schema()

        migrations = db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")
        self.assertEqual([row["version"] for row in migrations], [1, 2])

        tables = db.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name ASC"
        )
        table_names = {row["name"] for row in tables}
        for expected in (
            "users",
            "tasks",
            "workspaces",
            "workspace_members",
            "pages",
            "comments",
            "schema_migrations",
        ):
            self.assertIn(expected, table_names)

    def test_migration_1_to_2_backfills_legacy_users_and_orphan_tasks(self):
        db = Database("sqlite:///:memory:")
        with db.connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            for stmt in _split_sql_statements(SQLITE_SCHEMA):
                conn.execute(stmt)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
            conn.execute(
                "INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)",
                ("legacy_alice", "legacy_alice@example.com", "hash1"),
            )
            conn.execute(
                "INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)",
                ("legacy_bob", "legacy_bob@example.com", "hash2"),
            )
            conn.execute(
                "INSERT INTO tasks (user_id, title, description, status, priority) "
                "VALUES (?, ?, ?, ?, ?)",
                (1, "Legacy Task 1", "Desc 1", "todo", "high"),
            )
            conn.execute(
                "INSERT INTO tasks (user_id, title, description, status, priority) "
                "VALUES (?, ?, ?, ?, ?)",
                (1, "Legacy Task 2", "Desc 2", "done", "low"),
            )

        # Run Migration 2 via init_schema()
        db.init_schema()

        migrations = db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")
        self.assertEqual([row["version"] for row in migrations], [1, 2])

        alice_ws = db.fetch_one("SELECT * FROM workspaces WHERE owner_id = %s", (1,))
        bob_ws = db.fetch_one("SELECT * FROM workspaces WHERE owner_id = %s", (2,))
        self.assertIsNotNone(alice_ws)
        self.assertIsNotNone(bob_ws)
        self.assertEqual(alice_ws["name"], "Personal")
        self.assertEqual(bob_ws["name"], "Personal")

        alice_member = db.fetch_one(
            "SELECT role FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
            (alice_ws["id"], 1),
        )
        bob_member = db.fetch_one(
            "SELECT role FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
            (bob_ws["id"], 2),
        )
        self.assertEqual(alice_member["role"], "owner")
        self.assertEqual(bob_member["role"], "owner")

        alice_tasks = db.fetch_all("SELECT * FROM tasks WHERE user_id = %s ORDER BY id ASC", (1,))
        self.assertEqual(len(alice_tasks), 2)
        for task in alice_tasks:
            self.assertEqual(task["workspace_id"], alice_ws["id"])
            self.assertEqual(task["created_by"], 1)

        # Also verify orphaned task with workspace_id IS NULL on already-migrated schema
        db.execute(
            "INSERT INTO tasks (user_id, workspace_id, title) VALUES (%s, %s, %s)",
            (2, None, "Orphaned Task For Bob"),
        )
        with db.connection() as conn:
            _backfill_legacy_workspaces(db, conn)

        orphan_fixed = db.fetch_one(
            "SELECT workspace_id, created_by FROM tasks WHERE title = %s",
            ("Orphaned Task For Bob",),
        )
        self.assertEqual(orphan_fixed["workspace_id"], bob_ws["id"])
        self.assertEqual(orphan_fixed["created_by"], 2)

    def test_postgres_advisory_lock_call_sequence_and_unlock_on_error(self):
        fake_conn = _FakePgConn()
        db = Database("postgresql://user:pass@localhost:5432/taskdb")

        with mock.patch("app.db.psycopg.connect", return_value=fake_conn) as mock_connect:
            db.init_schema()

        mock_connect.assert_called_once()
        sql_list = [sql for sql, _ in fake_conn.events]
        lock_idx = fake_conn.events.index(("SELECT pg_advisory_lock(%s)", (PG_ADVISORY_LOCK_ID,)))
        unlock_idx = fake_conn.events.index(
            ("SELECT pg_advisory_unlock(%s)", (PG_ADVISORY_LOCK_ID,))
        )
        close_idx = fake_conn.events.index(("CLOSE", ()))
        schema_mig_idx = next(
            i for i, s in enumerate(sql_list) if "CREATE TABLE IF NOT EXISTS schema_migrations" in s
        )
        begin_idx = sql_list.index("BEGIN_TX")
        commit_idx = sql_list.index("COMMIT_TX")

        self.assertLess(lock_idx, schema_mig_idx)
        self.assertLess(schema_mig_idx, begin_idx)
        self.assertLess(begin_idx, commit_idx)
        self.assertLess(commit_idx, unlock_idx)
        self.assertLess(unlock_idx, close_idx)
        self.assertTrue(fake_conn.closed)

        # Unlock and close must still execute if a migration raises
        failing_conn = _FakePgConn(fail_on_sql_substring="CREATE TABLE IF NOT EXISTS users")
        with (
            mock.patch("app.db.psycopg.connect", return_value=failing_conn),
            self.assertRaises(RuntimeError),
        ):
                db.init_schema()

        self.assertIn(("SELECT pg_advisory_lock(%s)", (PG_ADVISORY_LOCK_ID,)), failing_conn.events)
        self.assertIn("ROLLBACK_TX", [sql for sql, _ in failing_conn.events])
        self.assertIn(
            ("SELECT pg_advisory_unlock(%s)", (PG_ADVISORY_LOCK_ID,)),
            failing_conn.events,
        )
        self.assertTrue(failing_conn.closed)


class RateLimitHardeningTestCase(unittest.TestCase):
    """Verify fixed-window rate limiting on auth and API routes."""

    def test_auth_and_api_rate_limiting_returns_429_with_headers_and_envelope(self):
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite:///:memory:",
                "REDIS_URL": "",
                "JWT_SECRET": "test-secret-key-at-least-32-bytes-long",
                "RATE_LIMIT_AUTH_PER_MIN": 2,
                "RATE_LIMIT_API_PER_MIN": 2,
            }
        )
        client = app.test_client()

        # Auth route rate limiting (login endpoint limit = 2)
        for expected_remaining in ("1", "0"):
            resp = client.post(
                "/api/auth/login",
                json={"username": "missing", "password": "wrong"},
            )
            self.assertEqual(resp.status_code, 401)
            self.assertEqual(resp.headers.get("X-RateLimit-Limit"), "2")
            self.assertEqual(resp.headers.get("X-RateLimit-Remaining"), expected_remaining)

        auth_limited = client.post(
            "/api/auth/login",
            json={"username": "missing", "password": "wrong"},
        )
        self.assertEqual(auth_limited.status_code, 429)
        self.assertEqual(auth_limited.headers.get("X-RateLimit-Limit"), "2")
        self.assertEqual(auth_limited.headers.get("X-RateLimit-Remaining"), "0")
        retry_after = int(auth_limited.headers.get("Retry-After", "0"))
        self.assertGreaterEqual(retry_after, 1)
        self.assertLessEqual(retry_after, 60)
        err = auth_limited.get_json()["error"]
        self.assertEqual(err["code"], "rate_limited")
        self.assertEqual(err["request_id"], auth_limited.headers.get("X-Request-ID"))

        # Register two users on /api/auth/register (separate endpoint bucket from login)
        alice_token = client.post(
            "/api/auth/register",
            json={"username": "alice", "email": "alice@example.com", "password": "secret123"},
        ).get_json()["access_token"]
        bob_token = client.post(
            "/api/auth/register",
            json={"username": "bob", "email": "bob@example.com", "password": "secret123"},
        ).get_json()["access_token"]

        # API route rate limiting per user (limit = 2)
        for expected_remaining in ("1", "0"):
            resp = client.get(
                "/api/auth/me",
                headers={"Authorization": f"Bearer {alice_token}"},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-RateLimit-Limit"), "2")
            self.assertEqual(resp.headers.get("X-RateLimit-Remaining"), expected_remaining)

        api_limited = client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {alice_token}"},
        )
        self.assertEqual(api_limited.status_code, 429)
        self.assertEqual(api_limited.headers.get("X-RateLimit-Limit"), "2")
        self.assertEqual(api_limited.headers.get("X-RateLimit-Remaining"), "0")
        self.assertGreaterEqual(int(api_limited.headers.get("Retry-After", "0")), 1)
        self.assertEqual(api_limited.get_json()["error"]["code"], "rate_limited")

        # Bob's per-user API quota is independent of Alice's
        bob_resp = client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {bob_token}"},
        )
        self.assertEqual(bob_resp.status_code, 200)
        self.assertEqual(bob_resp.headers.get("X-RateLimit-Remaining"), "1")


if __name__ == "__main__":
    unittest.main()
