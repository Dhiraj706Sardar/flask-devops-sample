import unittest

from app import create_app


class WorkspaceApiSmokeTestCase(unittest.TestCase):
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
        self.assertEqual(
            ready.get_json()["checks"],
            {"database": "ok", "cache": "ok"},
        )

        info = self.client.get("/api/info")
        self.assertEqual(info.status_code, 200)
        info_data = info.get_json()
        self.assertEqual(info_data["backends"], {"database": "sqlite", "cache": "memory"})
        self.assertIn("Collaborative Workspace API", info_data["purpose"])

    def test_home_serves_json_even_for_browser_accept_header(self):
        api_resp = self.client.get("/", headers={"Accept": "application/json"})
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(api_resp.mimetype, "application/json")
        self.assertEqual(api_resp.get_json()["status"], "running")
        self.assertEqual(api_resp.get_json()["api_base"], "/api")

        browser_resp = self.client.get("/", headers={"Accept": "text/html"})
        self.assertEqual(browser_resp.status_code, 200)
        self.assertEqual(browser_resp.mimetype, "application/json")
        browser_data = browser_resp.get_json()
        self.assertEqual(browser_data["status"], "running")
        self.assertEqual(browser_data["api_base"], "/api")

    def test_auth_register_login_me_and_logout_revocation(self):
        reg = self._register()
        self.assertEqual(reg.status_code, 201)
        reg_data = reg.get_json()
        token = reg_data["access_token"]
        self.assertEqual(reg_data["token_type"], "Bearer")
        default_ws = reg_data["default_workspace"]
        self.assertEqual(default_ws["name"], "Personal")
        self.assertEqual(default_ws["role"], "owner")
        self.assertEqual(default_ws["owner_id"], reg_data["user"]["id"])

        dup = self._register()
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()["error"]["code"], "conflict")

        me = self.client.get("/api/auth/me", headers=self._auth_headers(token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()["user"]["username"], "alice")

        good_login = self.client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "secret123"},
        )
        self.assertEqual(good_login.status_code, 200)
        self.assertIn("access_token", good_login.get_json())

        bad_login = self.client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "wrong-password"},
        )
        self.assertEqual(bad_login.status_code, 401)
        self.assertEqual(bad_login.get_json()["error"]["code"], "unauthorized")

        logout = self.client.post("/api/auth/logout", headers=self._auth_headers(token))
        self.assertEqual(logout.status_code, 200)

        revoked = self.client.get("/api/auth/me", headers=self._auth_headers(token))
        self.assertEqual(revoked.status_code, 401)
        revoked_err = revoked.get_json()["error"]
        self.assertEqual(revoked_err["code"], "unauthorized")
        self.assertTrue(revoked_err["request_id"])

    def test_workspace_task_crud_filtering_stats_and_ownership(self):
        alice_reg = self._register("alice", "alice@example.com").get_json()
        alice_token = alice_reg["access_token"]
        alice_ws_id = alice_reg["default_workspace"]["id"]
        bob_token = self._register("bob", "bob@example.com").get_json()["access_token"]

        # Legacy unscoped /api/tasks is removed in v3.0
        self.assertEqual(
            self.client.get("/api/tasks", headers=self._auth_headers(alice_token)).status_code,
            404,
        )

        tasks_url = f"/api/workspaces/{alice_ws_id}/tasks"
        unauth = self.client.get(tasks_url)
        self.assertEqual(unauth.status_code, 401)
        self.assertEqual(unauth.get_json()["error"]["code"], "unauthorized")

        created = self.client.post(
            tasks_url,
            headers=self._auth_headers(alice_token),
            json={
                "title": "Deploy Postgres StatefulSet",
                "description": "Use volumeClaimTemplates",
                "priority": "high",
                "status": "todo",
            },
        )
        self.assertEqual(created.status_code, 201)
        created_task = created.get_json()["task"]
        task_id = created_task["id"]
        self.assertEqual(created_task["workspace_id"], alice_ws_id)

        # First list populates cache; second list reads from cache
        first_list = self.client.get(
            f"{tasks_url}?priority=high",
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(first_list.status_code, 200)
        self.assertFalse(first_list.get_json()["cached"])
        self.assertEqual(len(first_list.get_json()["tasks"]), 1)

        second_list = self.client.get(
            f"{tasks_url}?priority=high",
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(second_list.status_code, 200)
        self.assertTrue(second_list.get_json()["cached"])

        # Bob is not a member of Alice's workspace -> 403 forbidden
        bob_get = self.client.get(
            f"{tasks_url}/{task_id}",
            headers=self._auth_headers(bob_token),
        )
        self.assertEqual(bob_get.status_code, 403)
        self.assertEqual(bob_get.get_json()["error"]["code"], "forbidden")

        bob_patch = self.client.patch(
            f"{tasks_url}/{task_id}",
            headers=self._auth_headers(bob_token),
            json={"status": "done"},
        )
        self.assertEqual(bob_patch.status_code, 403)

        bob_delete = self.client.delete(
            f"{tasks_url}/{task_id}",
            headers=self._auth_headers(bob_token),
        )
        self.assertEqual(bob_delete.status_code, 403)

        # Alice updates task status -> cache invalidated -> stats reflect update
        updated = self.client.patch(
            f"{tasks_url}/{task_id}",
            headers=self._auth_headers(alice_token),
            json={"status": "done"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["task"]["status"], "done")

        refreshed_list = self.client.get(
            f"{tasks_url}?priority=high",
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(refreshed_list.status_code, 200)
        self.assertFalse(refreshed_list.get_json()["cached"])
        self.assertEqual(refreshed_list.get_json()["tasks"][0]["status"], "done")

        stats = self.client.get(
            f"{tasks_url}/stats",
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.get_json()["total"], 1)
        self.assertEqual(stats.get_json()["by_status"]["done"], 1)

        soft_deleted = self.client.delete(
            f"{tasks_url}/{task_id}",
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(soft_deleted.status_code, 200)
        self.assertTrue(soft_deleted.get_json()["trashed"])

        active_after_trash = self.client.get(
            tasks_url,
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(active_after_trash.status_code, 200)
        self.assertEqual(active_after_trash.get_json()["total"], 0)

        hard_deleted = self.client.delete(
            f"{tasks_url}/{task_id}?permanent=true",
            headers=self._auth_headers(alice_token),
        )
        self.assertEqual(hard_deleted.status_code, 200)
        self.assertTrue(hard_deleted.get_json()["deleted"])
        self.assertEqual(
            self.client.get(
                f"{tasks_url}/{task_id}",
                headers=self._auth_headers(alice_token),
            ).status_code,
            404,
        )


if __name__ == "__main__":
    unittest.main()
