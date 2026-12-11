import unittest

from app import create_app


class TaskTrackerTestCase(unittest.TestCase):
    """Integration-style unit tests using in-memory SQLite and cache."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite:///:memory:",
                "REDIS_URL": "",
                "JWT_SECRET": "test-secret-key-at-least-32-bytes-long",
                "JWT_EXPIRES_SECONDS": 3600,
            }
        )
        self.client = self.app.test_client()

    def _register(self, username="alice", email="alice@example.com", password="secret123"):
        return self.client.post(
            "/api/auth/register",
            json={"username": username, "email": email, "password": password},
        )

    def _auth_headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_health_ready_and_info_endpoints(self):
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json(), {"status": "healthy"})

        ready = self.client.get("/ready")
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.get_json()["status"], "ready")

        info = self.client.get("/api/info")
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.get_json()["backends"], {"database": "sqlite", "cache": "memory"})

    def test_home_serves_json_for_api_and_html_for_browser(self):
        api_resp = self.client.get("/", headers={"Accept": "application/json"})
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(api_resp.get_json()["status"], "running")

        html_resp = self.client.get("/", headers={"Accept": "text/html"})
        self.assertEqual(html_resp.status_code, 200)
        self.assertIn(b"Task Tracker", html_resp.data)

    def test_auth_register_login_me_and_logout_revocation(self):
        reg = self._register()
        self.assertEqual(reg.status_code, 201)
        token = reg.get_json()["access_token"]

        dup = self._register()
        self.assertEqual(dup.status_code, 409)

        me = self.client.get("/api/auth/me", headers=self._auth_headers(token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()["user"]["username"], "alice")

        bad_login = self.client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "wrong-password"},
        )
        self.assertEqual(bad_login.status_code, 401)

        logout = self.client.post("/api/auth/logout", headers=self._auth_headers(token))
        self.assertEqual(logout.status_code, 200)

        revoked = self.client.get("/api/auth/me", headers=self._auth_headers(token))
        self.assertEqual(revoked.status_code, 401)

    def test_task_crud_filtering_stats_and_ownership(self):
        alice_token = self._register("alice", "alice@example.com").get_json()["access_token"]
        bob_token = self._register("bob", "bob@example.com").get_json()["access_token"]

        unauth = self.client.get("/api/tasks")
        self.assertEqual(unauth.status_code, 401)

        created = self.client.post(
            "/api/tasks",
            headers=self._auth_headers(alice_token),
            json={
                "title": "Deploy Postgres StatefulSet",
                "description": "Use volumeClaimTemplates",
                "priority": "high",
                "status": "todo",
            },
        )
        self.assertEqual(created.status_code, 201)
        task_id = created.get_json()["task"]["id"]

        # First list populates cache; second list reads from cache
        first_list = self.client.get("/api/tasks?priority=high", headers=self._auth_headers(alice_token))
        self.assertEqual(first_list.status_code, 200)
        self.assertFalse(first_list.get_json()["cached"])
        self.assertEqual(len(first_list.get_json()["tasks"]), 1)

        second_list = self.client.get("/api/tasks?priority=high", headers=self._auth_headers(alice_token))
        self.assertEqual(second_list.status_code, 200)
        self.assertTrue(second_list.get_json()["cached"])

        # Bob cannot read, update, or delete Alice's task
        self.assertEqual(
            self.client.get(f"/api/tasks/{task_id}", headers=self._auth_headers(bob_token)).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/tasks/{task_id}",
                headers=self._auth_headers(bob_token),
                json={"status": "done"},
            ).status_code,
            404,
        )

        # Alice updates task status -> cache invalidated -> stats reflect update
        updated = self.client.patch(
            f"/api/tasks/{task_id}",
            headers=self._auth_headers(alice_token),
            json={"status": "done"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["task"]["status"], "done")

        stats = self.client.get("/api/tasks/stats", headers=self._auth_headers(alice_token))
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.get_json()["total"], 1)
        self.assertEqual(stats.get_json()["by_status"]["done"], 1)

        deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self._auth_headers(alice_token))
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/tasks/{task_id}", headers=self._auth_headers(alice_token)).status_code,
            404,
        )


if __name__ == "__main__":
    unittest.main()
