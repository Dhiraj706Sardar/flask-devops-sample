import datetime as dt
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from app import create_app


class WorkspaceTestCaseBase(unittest.TestCase):
    """Shared test harness for Release 1 workspace integration and RBAC tests."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite:///:memory:",
                "REDIS_URL": "",
                "JWT_SECRET": "test-secret-key-at-least-32-bytes-long",
                "JWT_EXPIRES_SECONDS": 3600,
                "RATE_LIMIT_AUTH_PER_MIN": 1000,
                "RATE_LIMIT_API_PER_MIN": 1000,
            }
        )
        self.client = self.app.test_client()

    def _auth_headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def _register(self, username: str, email: str, password: str = "secret123") -> dict:
        resp = self.client.post(
            "/api/auth/register",
            json={"username": username, "email": email, "password": password},
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()

    def _create_workspace(self, token: str, name: str, slug: str | None = None) -> dict:
        payload: dict = {"name": name}
        if slug is not None:
            payload["slug"] = slug
        resp = self.client.post(
            "/api/workspaces",
            headers=self._auth_headers(token),
            json=payload,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["workspace"]

    def _invite_member(
        self,
        token: str,
        ws_id: int,
        role: str,
        *,
        email: str | None = None,
        username: str | None = None,
    ) -> dict:
        payload: dict = {"role": role}
        if email is not None:
            payload["email"] = email
        if username is not None:
            payload["username"] = username
        resp = self.client.post(
            f"/api/workspaces/{ws_id}/members",
            headers=self._auth_headers(token),
            json=payload,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["member"]

    def _create_page(self, token: str, ws_id: int, **kwargs) -> dict:
        resp = self.client.post(
            f"/api/workspaces/{ws_id}/pages",
            headers=self._auth_headers(token),
            json=kwargs,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["page"]

    def _create_task(self, token: str, ws_id: int, **kwargs) -> dict:
        resp = self.client.post(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(token),
            json=kwargs,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["task"]

    def _create_comment(self, token: str, ws_id: int, **kwargs) -> dict:
        resp = self.client.post(
            f"/api/workspaces/{ws_id}/comments",
            headers=self._auth_headers(token),
            json=kwargs,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["comment"]

    def _setup_team_workspace(self) -> tuple[int, dict[str, dict]]:
        users: dict[str, dict] = {}
        for role in ("owner", "admin", "editor", "commenter", "viewer", "outsider"):
            reg = self._register(role, f"{role}@example.com")
            users[role] = {
                "id": reg["user"]["id"],
                "username": reg["user"]["username"],
                "email": reg["user"]["email"],
                "token": reg["access_token"],
                "personal_ws_id": reg["default_workspace"]["id"],
            }
        ws = self._create_workspace(users["owner"]["token"], "Platform Engineering")
        ws_id = ws["id"]
        for role in ("admin", "editor", "commenter", "viewer"):
            self._invite_member(
                users["owner"]["token"],
                ws_id,
                role,
                email=users[role]["email"],
            )
        return ws_id, users


class TestWorkspacesAndRBAC(WorkspaceTestCaseBase):
    """T-07, T-08, J1, J2: Auth, Personal Workspace, Workspaces & Members RBAC."""

    def test_register_auto_creates_personal_workspace_and_slug_fallbacks(self):
        alice = self._register("alice", "alice@example.com")
        default_ws = alice["default_workspace"]
        self.assertEqual(default_ws["name"], "Personal")
        self.assertEqual(default_ws["slug"], "personal-alice")
        self.assertEqual(default_ws["role"], "owner")
        self.assertEqual(default_ws["owner_id"], alice["user"]["id"])

        ws_list = self.client.get(
            "/api/workspaces",
            headers=self._auth_headers(alice["access_token"]),
        )
        self.assertEqual(ws_list.status_code, 200)
        ws_data = ws_list.get_json()
        self.assertEqual(ws_data["total"], 1)
        self.assertEqual(ws_data["workspaces"][0]["slug"], "personal-alice")

        # Punctuation-only username falls back to "personal-user"
        dots = self._register("...", "dots@example.com")
        self.assertEqual(dots["default_workspace"]["slug"], "personal-user")
        self.assertEqual(dots["default_workspace"]["role"], "owner")

        # Second punctuation-only username resolves collision with "-2"
        bangs = self._register("!!!", "bangs@example.com")
        self.assertEqual(bangs["default_workspace"]["slug"], "personal-user-2")

        # Login with email and /me + logout revocation
        login = self.client.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "secret123"},
        )
        self.assertEqual(login.status_code, 200)
        login_token = login.get_json()["access_token"]
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self._auth_headers(login_token)).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/api/auth/logout", headers=self._auth_headers(login_token)).status_code,
            200,
        )
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self._auth_headers(login_token)).status_code,
            401,
        )

    def test_workspace_crud_slug_generation_and_collisions(self):
        alice = self._register("alice", "alice@example.com")
        token = alice["access_token"]

        ws1 = self._create_workspace(token, "Platform Engineering")
        self.assertEqual(ws1["slug"], "platform-engineering")
        self.assertEqual(ws1["role"], "owner")

        # Auto-slug collision resolves to -2
        ws2 = self._create_workspace(token, "Platform Engineering")
        self.assertEqual(ws2["slug"], "platform-engineering-2")

        # Emoji-only workspace name falls back to "workspace" and collides to "workspace-2"
        emoji_ws1 = self._create_workspace(token, "🚀")
        self.assertEqual(emoji_ws1["slug"], "workspace")
        emoji_ws2 = self._create_workspace(token, "🔥")
        self.assertEqual(emoji_ws2["slug"], "workspace-2")

        # Explicit duplicate slug returns 409 conflict
        dup_slug = self.client.post(
            "/api/workspaces",
            headers=self._auth_headers(token),
            json={"name": "Another", "slug": "platform-engineering"},
        )
        self.assertEqual(dup_slug.status_code, 409)
        self.assertEqual(dup_slug.get_json()["error"]["code"], "conflict")

        # Invalid explicit slug returns 400
        bad_slug = self.client.post(
            "/api/workspaces",
            headers=self._auth_headers(token),
            json={"name": "Bad", "slug": "INVALID_SLUG!"},
        )
        self.assertEqual(bad_slug.status_code, 400)

        # Pagination check (1 personal + 4 created = 5 total)
        page1 = self.client.get(
            "/api/workspaces?limit=2&offset=1",
            headers=self._auth_headers(token),
        )
        self.assertEqual(page1.status_code, 200)
        p1_data = page1.get_json()
        self.assertEqual(p1_data["total"], 5)
        self.assertEqual(p1_data["limit"], 2)
        self.assertEqual(p1_data["offset"], 1)
        self.assertEqual(len(p1_data["workspaces"]), 2)

        # Update workspace slug collision returns 409; valid update succeeds
        patch_conflict = self.client.patch(
            f"/api/workspaces/{ws2['id']}",
            headers=self._auth_headers(token),
            json={"slug": "platform-engineering"},
        )
        self.assertEqual(patch_conflict.status_code, 409)

        patch_ok = self.client.patch(
            f"/api/workspaces/{ws2['id']}",
            headers=self._auth_headers(token),
            json={"name": "Platform SRE", "slug": "platform-sre"},
        )
        self.assertEqual(patch_ok.status_code, 200)
        self.assertEqual(patch_ok.get_json()["workspace"]["name"], "Platform SRE")
        self.assertEqual(patch_ok.get_json()["workspace"]["slug"], "platform-sre")

    def test_member_invitation_lookup_and_isolation(self):
        ws_id, users = self._setup_team_workspace()
        owner_token = users["owner"]["token"]

        # Invite a fresh user by username
        frank = self._register("frank", "frank@example.com")
        added = self._invite_member(owner_token, ws_id, "viewer", username="frank")
        self.assertEqual(added["user_id"], frank["user"]["id"])
        self.assertEqual(added["role"], "viewer")

        # Duplicate member -> 409
        dup_resp = self.client.post(
            f"/api/workspaces/{ws_id}/members",
            headers=self._auth_headers(owner_token),
            json={"email": "frank@example.com", "role": "editor"},
        )
        self.assertEqual(dup_resp.status_code, 409)

        # Unknown user -> 404
        unknown_resp = self.client.post(
            f"/api/workspaces/{ws_id}/members",
            headers=self._auth_headers(owner_token),
            json={"email": "nobody@example.com", "role": "viewer"},
        )
        self.assertEqual(unknown_resp.status_code, 404)

        # Invalid role -> 400
        bad_role = self.client.post(
            f"/api/workspaces/{ws_id}/members",
            headers=self._auth_headers(owner_token),
            json={"username": "outsider", "role": "superadmin"},
        )
        self.assertEqual(bad_role.status_code, 400)

        # Non-member isolation -> 403; missing workspace -> 404
        outsider_resp = self.client.get(
            f"/api/workspaces/{ws_id}",
            headers=self._auth_headers(users["outsider"]["token"]),
        )
        self.assertEqual(outsider_resp.status_code, 403)

        missing_resp = self.client.get(
            "/api/workspaces/999999",
            headers=self._auth_headers(owner_token),
        )
        self.assertEqual(missing_resp.status_code, 404)

    def test_role_hierarchy_last_owner_invariant_and_self_leave(self):
        ws_id, users = self._setup_team_workspace()
        owner_id = users["owner"]["id"]
        owner_token = users["owner"]["token"]
        admin_id = users["admin"]["id"]
        admin_token = users["admin"]["token"]
        editor_id = users["editor"]["id"]
        editor_token = users["editor"]["token"]
        outsider_id = users["outsider"]["id"]

        # Admin cannot invite as owner (403)
        admin_invite_owner = self.client.post(
            f"/api/workspaces/{ws_id}/members",
            headers=self._auth_headers(admin_token),
            json={"email": "outsider@example.com", "role": "owner"},
        )
        self.assertEqual(admin_invite_owner.status_code, 403)

        # Admin cannot promote editor to owner (403)
        admin_promote_owner = self.client.patch(
            f"/api/workspaces/{ws_id}/members/{editor_id}",
            headers=self._auth_headers(admin_token),
            json={"role": "owner"},
        )
        self.assertEqual(admin_promote_owner.status_code, 403)

        # Admin cannot modify or remove owner (403)
        self.assertEqual(
            self.client.patch(
                f"/api/workspaces/{ws_id}/members/{owner_id}",
                headers=self._auth_headers(admin_token),
                json={"role": "admin"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/workspaces/{ws_id}/members/{owner_id}",
                headers=self._auth_headers(admin_token),
            ).status_code,
            403,
        )

        # Sole owner cannot demote or remove self -> 409 last_owner_protected
        demote_sole = self.client.patch(
            f"/api/workspaces/{ws_id}/members/{owner_id}",
            headers=self._auth_headers(owner_token),
            json={"role": "admin"},
        )
        self.assertEqual(demote_sole.status_code, 409)
        self.assertEqual(demote_sole.get_json()["error"]["code"], "last_owner_protected")

        leave_sole = self.client.delete(
            f"/api/workspaces/{ws_id}/members/{owner_id}",
            headers=self._auth_headers(owner_token),
        )
        self.assertEqual(leave_sole.status_code, 409)
        self.assertEqual(leave_sole.get_json()["error"]["code"], "last_owner_protected")

        # Promote admin to second owner; original owner leaves and owner_id reassigns
        promote_ok = self.client.patch(
            f"/api/workspaces/{ws_id}/members/{admin_id}",
            headers=self._auth_headers(owner_token),
            json={"role": "owner"},
        )
        self.assertEqual(promote_ok.status_code, 200)
        self.assertEqual(promote_ok.get_json()["member"]["role"], "owner")

        owner_leave = self.client.delete(
            f"/api/workspaces/{ws_id}/members/{owner_id}",
            headers=self._auth_headers(owner_token),
        )
        self.assertEqual(owner_leave.status_code, 200)
        self.assertTrue(owner_leave.get_json()["removed"])

        ws_detail = self.client.get(
            f"/api/workspaces/{ws_id}",
            headers=self._auth_headers(admin_token),
        )
        self.assertEqual(ws_detail.status_code, 200)
        self.assertEqual(ws_detail.get_json()["workspace"]["owner_id"], admin_id)

        # Non-owner self-leave succeeds; DELETE non-member returns 404
        editor_leave = self.client.delete(
            f"/api/workspaces/{ws_id}/members/{editor_id}",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(editor_leave.status_code, 200)
        self.assertEqual(
            self.client.get(
                f"/api/workspaces/{ws_id}",
                headers=self._auth_headers(editor_token),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/workspaces/{ws_id}/members/{outsider_id}",
                headers=self._auth_headers(admin_token),
            ).status_code,
            404,
        )


class TestPagesBlocksAndTrash(WorkspaceTestCaseBase):
    """T-09, J3, J6: Hierarchical Pages, Blocks, Concurrency & Trash."""

    def test_nested_pages_filtering_pagination_and_blocks(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        viewer_token = users["viewer"]["token"]

        all_blocks = [
            {"id": "b1", "type": "paragraph", "content": "Intro text"},
            {"id": "b2", "type": "heading_1", "content": "H1"},
            {"id": "b3", "type": "heading_2", "content": "H2"},
            {"id": "b4", "type": "heading_3", "content": "H3"},
            {"id": "b5", "type": "bulleted_list", "content": "Item"},
            {"id": "b6", "type": "numbered_list", "content": "Step 1"},
            {"id": "b7", "type": "to_do", "content": {"text": "Check", "checked": True}},
            {"id": "b8", "type": "code", "content": "kubectl get pods", "language": "bash"},
            {"id": "b9", "type": "quote", "content": "Quote"},
            {"id": "b10", "type": "callout", "content": "Verify lag", "icon": "⚠️"},
            {"id": "b11", "type": "divider"},
        ]

        root = self._create_page(
            editor_token,
            ws_id,
            title="Kubernetes Runbooks",
            icon="📘",
            is_favorite=True,
            blocks=all_blocks,
        )
        self.assertEqual(len(root["blocks"]), 11)
        self.assertEqual(root["blocks"][10]["content"], {})
        self.assertTrue(root["is_favorite"])
        self.assertFalse(root["is_trashed"])

        child = self._create_page(
            editor_token,
            ws_id,
            title="Postgres Failover",
            parent_id=root["id"],
            icon="🐘",
        )
        grandchild = self._create_page(
            editor_token,
            ws_id,
            title="Replica Promotion",
            parent_id=child["id"],
        )

        # Page detail includes non-trashed children
        detail = self.client.get(
            f"/api/workspaces/{ws_id}/pages/{root['id']}",
            headers=self._auth_headers(viewer_token),
        )
        self.assertEqual(detail.status_code, 200)
        detail_json = detail.get_json()
        self.assertEqual(len(detail_json["children"]), 1)
        self.assertEqual(detail_json["children"][0]["id"], child["id"])

        # Filtering: root, parent_id, favorite, pagination
        root_list = self.client.get(
            f"/api/workspaces/{ws_id}/pages?parent_id=root",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(root_list["total"], 1)
        self.assertEqual(root_list["pages"][0]["id"], root["id"])
        self.assertFalse(root_list["cached"])

        # Second identical call hits cache
        root_cached = self.client.get(
            f"/api/workspaces/{ws_id}/pages?parent_id=root",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertTrue(root_cached["cached"])

        child_list = self.client.get(
            f"/api/workspaces/{ws_id}/pages?parent_id={child['id']}",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(child_list["total"], 1)
        self.assertEqual(child_list["pages"][0]["id"], grandchild["id"])

        fav_list = self.client.get(
            f"/api/workspaces/{ws_id}/pages?favorite=true",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(fav_list["total"], 1)
        self.assertEqual(fav_list["pages"][0]["id"], root["id"])

        paged = self.client.get(
            f"/api/workspaces/{ws_id}/pages?limit=1&offset=1",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(paged["total"], 3)
        self.assertEqual(paged["limit"], 1)
        self.assertEqual(paged["offset"], 1)
        self.assertEqual(len(paged["pages"]), 1)

        # Invalid block type and >500 blocks rejected with 400
        bad_block = self.client.post(
            f"/api/workspaces/{ws_id}/pages",
            headers=self._auth_headers(editor_token),
            json={"title": "Bad", "blocks": [{"id": "x", "type": "video", "content": "url"}]},
        )
        self.assertEqual(bad_block.status_code, 400)

        too_many = [
            {"id": f"b{i}", "type": "paragraph", "content": "x"}
            for i in range(501)
        ]
        over_limit = self.client.post(
            f"/api/workspaces/{ws_id}/pages",
            headers=self._auth_headers(editor_token),
            json={"title": "Too Many", "blocks": too_many},
        )
        self.assertEqual(over_limit.status_code, 400)

    def test_page_cycle_detection_trashed_parent_and_max_depth(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]

        a = self._create_page(editor_token, ws_id, title="A")
        b = self._create_page(editor_token, ws_id, title="B", parent_id=a["id"])
        c = self._create_page(editor_token, ws_id, title="C", parent_id=b["id"])

        # Self-parent -> 409 cycle_detected
        self_parent = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{a['id']}",
            headers=self._auth_headers(editor_token),
            json={"parent_id": a["id"]},
        )
        self.assertEqual(self_parent.status_code, 409)
        self.assertEqual(self_parent.get_json()["error"]["code"], "cycle_detected")

        # Ancestor into descendant -> 409 cycle_detected
        cycle = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{a['id']}",
            headers=self._auth_headers(editor_token),
            json={"parent_id": c["id"]},
        )
        self.assertEqual(cycle.status_code, 409)
        self.assertEqual(cycle.get_json()["error"]["code"], "cycle_detected")

        # Trashed parent rejected on create and move -> 409 cannot_nest_under_trashed_page
        trashed_root = self._create_page(editor_token, ws_id, title="Trashed Root")
        self.client.delete(
            f"/api/workspaces/{ws_id}/pages/{trashed_root['id']}",
            headers=self._auth_headers(editor_token),
        )
        nest_create = self.client.post(
            f"/api/workspaces/{ws_id}/pages",
            headers=self._auth_headers(editor_token),
            json={"title": "Orphan", "parent_id": trashed_root["id"]},
        )
        self.assertEqual(nest_create.status_code, 409)
        self.assertEqual(
            nest_create.get_json()["error"]["code"],
            "cannot_nest_under_trashed_page",
        )

        # Max depth 20 enforcement
        parent_id = None
        chain_ids = []
        for depth in range(1, 21):
            p = self._create_page(
                editor_token,
                ws_id,
                title=f"Depth {depth}",
                parent_id=parent_id,
            )
            chain_ids.append(p["id"])
            parent_id = p["id"]

        depth_21 = self.client.post(
            f"/api/workspaces/{ws_id}/pages",
            headers=self._auth_headers(editor_token),
            json={"title": "Depth 21", "parent_id": chain_ids[-1]},
        )
        self.assertEqual(depth_21.status_code, 400)
        self.assertEqual(depth_21.get_json()["error"]["code"], "validation_error")

        # Moving 3-level subtree (A->B->C) under depth 18 exceeds max depth 20 -> 400
        move_deep = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{a['id']}",
            headers=self._auth_headers(editor_token),
            json={"parent_id": chain_ids[17]},
        )
        self.assertEqual(move_deep.status_code, 400)

    def test_optimistic_concurrency_and_explicit_null_falsy_patch(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]

        parent = self._create_page(editor_token, ws_id, title="Parent")
        page = self._create_page(
            editor_token,
            ws_id,
            title="Child",
            parent_id=parent["id"],
            icon="📄",
            is_favorite=True,
            blocks=[{"id": "b1", "type": "paragraph", "content": "v1"}],
        )
        initial_ts = page["updated_at"]

        # Matching expected_updated_at succeeds and advances updated_at monotonically
        ok_patch = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{page['id']}",
            headers=self._auth_headers(editor_token),
            json={"title": "Child v2", "expected_updated_at": initial_ts},
        )
        self.assertEqual(ok_patch.status_code, 200)
        updated_page = ok_patch.get_json()["page"]
        self.assertNotEqual(updated_page["updated_at"], initial_ts)

        # Stale expected_updated_at (even within same second) returns 409 stale_revision
        stale_patch = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{page['id']}",
            headers=self._auth_headers(editor_token),
            json={"title": "Overwrite", "expected_updated_at": initial_ts},
        )
        self.assertEqual(stale_patch.status_code, 409)
        err = stale_patch.get_json()["error"]
        self.assertEqual(err["code"], "stale_revision")
        self.assertEqual(err["details"]["current_updated_at"], updated_page["updated_at"])

        # Explicit null parent_id moves to root; falsy is_favorite=False/icon=""/blocks=[] clear fields
        clear_patch = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{page['id']}",
            headers=self._auth_headers(editor_token),
            json={
                "parent_id": None,
                "is_favorite": False,
                "icon": "",
                "blocks": [],
            },
        )
        self.assertEqual(clear_patch.status_code, 200)
        cleared = clear_patch.get_json()["page"]
        self.assertIsNone(cleared["parent_id"])
        self.assertFalse(cleared["is_favorite"])
        self.assertEqual(cleared["icon"], "")
        self.assertEqual(cleared["blocks"], [])

    def test_page_trash_cascade_restore_and_permanent_delete(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        admin_token = users["admin"]["token"]

        parent = self._create_page(editor_token, ws_id, title="Runbooks")
        child = self._create_page(editor_token, ws_id, title="Failover", parent_id=parent["id"])
        grandchild = self._create_page(editor_token, ws_id, title="Steps", parent_id=child["id"])

        # Restore on non-trashed page -> 409
        not_trashed = self.client.post(
            f"/api/workspaces/{ws_id}/pages/{parent['id']}/restore",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(not_trashed.status_code, 409)

        # Soft-delete cascades to subtree
        trash_resp = self.client.delete(
            f"/api/workspaces/{ws_id}/pages/{parent['id']}",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(trash_resp.status_code, 200)
        trash_data = trash_resp.get_json()
        self.assertTrue(trash_data["trashed"])
        self.assertEqual(set(trash_data["affected_ids"]), {parent["id"], child["id"], grandchild["id"]})

        # Trash metadata present on trashed pages
        trashed_list = self.client.get(
            f"/api/workspaces/{ws_id}/pages?trashed=true",
            headers=self._auth_headers(editor_token),
        ).get_json()
        self.assertEqual(trashed_list["total"], 3)
        for p in trashed_list["pages"]:
            self.assertTrue(p["is_trashed"])
            self.assertEqual(p["retention_days"], 30)
            self.assertIsNotNone(p["deleted_at"])
            self.assertIsNotNone(p["expires_at"])

        # Editing trashed page returns 409
        edit_trashed = self.client.patch(
            f"/api/workspaces/{ws_id}/pages/{child['id']}",
            headers=self._auth_headers(editor_token),
            json={"title": "Edited in trash"},
        )
        self.assertEqual(edit_trashed.status_code, 409)

        # Restore child while parent remains trashed -> re-parents to root (parent_id=None)
        restore_child = self.client.post(
            f"/api/workspaces/{ws_id}/pages/{child['id']}/restore",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(restore_child.status_code, 200)
        restored = restore_child.get_json()["page"]
        self.assertFalse(restored["is_trashed"])
        self.assertIsNone(restored["parent_id"])
        self.assertIsNone(restored["deleted_at"])
        self.assertIsNone(restored["expires_at"])

        # Link a task and add a comment on restored child page, then test permanent delete
        linked_task = self._create_task(
            editor_token,
            ws_id,
            title="Verify failover",
            page_id=child["id"],
        )
        self._create_comment(
            editor_token,
            ws_id,
            target_type="page",
            target_id=child["id"],
            body="Add RTO target",
        )

        # Editor forbidden from ?permanent=true (403)
        perm_editor = self.client.delete(
            f"/api/workspaces/{ws_id}/pages/{child['id']}?permanent=true",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(perm_editor.status_code, 403)

        # Admin allowed -> deletes page, deletes page comments, nulls tasks.page_id
        perm_admin = self.client.delete(
            f"/api/workspaces/{ws_id}/pages/{child['id']}?permanent=true",
            headers=self._auth_headers(admin_token),
        )
        self.assertEqual(perm_admin.status_code, 200)
        self.assertTrue(perm_admin.get_json()["deleted"])

        self.assertEqual(
            self.client.get(
                f"/api/workspaces/{ws_id}/pages/{child['id']}",
                headers=self._auth_headers(admin_token),
            ).status_code,
            404,
        )
        task_after = self.client.get(
            f"/api/workspaces/{ws_id}/tasks/{linked_task['id']}",
            headers=self._auth_headers(admin_token),
        )
        self.assertEqual(task_after.status_code, 200)
        self.assertIsNone(task_after.get_json()["task"]["page_id"])


class TestWorkspaceTasks(WorkspaceTestCaseBase):
    """T-10, J4, J6: Workspace-Scoped Tasks, Kanban, Filtering, Stats & Cache."""

    def test_task_crud_normalization_and_explicit_null_clearing(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        admin_id = users["admin"]["id"]

        page = self._create_page(editor_token, ws_id, title="Runbook")
        task = self._create_task(
            editor_token,
            ws_id,
            title="Test pg_basebackup restore",
            description="Verify PITR",
            status="todo",
            priority="high",
            page_id=page["id"],
            assignee_id=admin_id,
            due_date="2026-12-20T18:30:00Z",
            tags=[" SRE ", "DB"],
            position=0,
        )
        self.assertEqual(task["due_date"], "2026-12-20")
        self.assertEqual(task["tags"], ["sre", "db"])
        self.assertEqual(task["position"], 0)
        self.assertEqual(task["page_id"], page["id"])
        self.assertEqual(task["assignee_id"], admin_id)
        self.assertFalse(task["is_trashed"])

        # Explicit null clears page_id, assignee_id, due_date; tags=[] clears tags
        patched = self.client.patch(
            f"/api/workspaces/{ws_id}/tasks/{task['id']}",
            headers=self._auth_headers(editor_token),
            json={
                "page_id": None,
                "assignee_id": None,
                "due_date": None,
                "tags": [],
                "position": 0,
                "status": "in_progress",
            },
        )
        self.assertEqual(patched.status_code, 200)
        updated = patched.get_json()["task"]
        self.assertIsNone(updated["page_id"])
        self.assertIsNone(updated["assignee_id"])
        self.assertIsNone(updated["due_date"])
        self.assertEqual(updated["tags"], [])
        self.assertEqual(updated["position"], 0)
        self.assertEqual(updated["status"], "in_progress")

    def test_task_cross_workspace_and_trashed_validation(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        other_ws_id = users["editor"]["personal_ws_id"]
        other_page = self._create_page(editor_token, other_ws_id, title="Personal Note")

        # Cross-workspace page_id -> 400 page_not_in_workspace
        cross_page = self.client.post(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(editor_token),
            json={"title": "Bad link", "page_id": other_page["id"]},
        )
        self.assertEqual(cross_page.status_code, 400)
        self.assertEqual(cross_page.get_json()["error"]["code"], "page_not_in_workspace")

        # Trashed page_id -> 409 conflict
        ws_page = self._create_page(editor_token, ws_id, title="Soon trashed")
        self.client.delete(
            f"/api/workspaces/{ws_id}/pages/{ws_page['id']}",
            headers=self._auth_headers(editor_token),
        )
        trashed_link = self.client.post(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(editor_token),
            json={"title": "Trashed link", "page_id": ws_page["id"]},
        )
        self.assertEqual(trashed_link.status_code, 409)

        # Non-member assignee_id -> 400 assignee_not_workspace_member
        bad_assignee = self.client.post(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(editor_token),
            json={"title": "Bad assignee", "assignee_id": users["outsider"]["id"]},
        )
        self.assertEqual(bad_assignee.status_code, 400)
        self.assertEqual(
            bad_assignee.get_json()["error"]["code"],
            "assignee_not_workspace_member",
        )

    def test_task_filtering_kanban_ordering_stats_and_cache(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        viewer_token = users["viewer"]["token"]
        admin_id = users["admin"]["id"]

        today = dt.datetime.now(dt.UTC).date()
        yesterday = (today - dt.timedelta(days=1)).isoformat()
        next_week = (today + dt.timedelta(days=7)).isoformat()

        page = self._create_page(editor_token, ws_id, title="Sprint")
        t1 = self._create_task(
            editor_token,
            ws_id,
            title="Overdue Todo",
            status="todo",
            priority="high",
            assignee_id=admin_id,
            page_id=page["id"],
            due_date=yesterday,
            tags=["sre", "db"],
            position=1,
        )
        t2 = self._create_task(
            editor_token,
            ws_id,
            title="First Board Card",
            status="todo",
            priority="medium",
            assignee_id=admin_id,
            due_date=next_week,
            tags=["sre"],
            position=0,
        )
        t3 = self._create_task(
            editor_token,
            ws_id,
            title="Second at Pos 1",
            status="in_progress",
            priority="low",
            due_date=yesterday,
            tags=["SRE"],
            position=1,
        )
        self._create_task(
            editor_token,
            ws_id,
            title="Past Done Not Overdue",
            status="done",
            priority="low",
            due_date=yesterday,
            position=2,
        )
        trashed_task = self._create_task(
            editor_token,
            ws_id,
            title="Trashed Overdue",
            status="todo",
            priority="high",
            due_date=yesterday,
            position=3,
        )
        self.client.delete(
            f"/api/workspaces/{ws_id}/tasks/{trashed_task['id']}",
            headers=self._auth_headers(editor_token),
        )

        # Kanban order: position ASC, id DESC -> t2 (pos 0), t3 (pos 1, higher id), t1 (pos 1, lower id)
        board = self.client.get(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertFalse(board["cached"])
        self.assertEqual([t["id"] for t in board["tasks"][:3]], [t2["id"], t3["id"], t1["id"]])

        # Cache hit on repeat GET
        board_cached = self.client.get(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertTrue(board_cached["cached"])

        # Pre-pagination tag total (3 active tasks have 'sre')
        tag_paged = self.client.get(
            f"/api/workspaces/{ws_id}/tasks?tag=SRE&limit=2&offset=1",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(tag_paged["total"], 3)
        self.assertEqual(len(tag_paged["tasks"]), 2)

        # Filters: status, priority, assignee_id, page_id, due_from/due_to, trashed
        filtered = self.client.get(
            f"/api/workspaces/{ws_id}/tasks?status=todo&priority=high&assignee_id={admin_id}"
            f"&page_id={page['id']}&due_from={yesterday}&due_to={yesterday}",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["tasks"][0]["id"], t1["id"])

        trashed_only = self.client.get(
            f"/api/workspaces/{ws_id}/tasks?trashed=true",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(trashed_only["total"], 1)
        self.assertEqual(trashed_only["tasks"][0]["id"], trashed_task["id"])

        # Stats: 4 active tasks, overdue == 2 (t1 todo + t3 in_progress; done & trashed excluded)
        stats = self.client.get(
            f"/api/workspaces/{ws_id}/tasks/stats",
            headers=self._auth_headers(viewer_token),
        )
        self.assertEqual(stats.status_code, 200)
        s_data = stats.get_json()
        self.assertEqual(s_data["total"], 4)
        self.assertEqual(s_data["by_status"], {"done": 1, "in_progress": 1, "todo": 2})
        self.assertEqual(s_data["by_priority"], {"high": 1, "low": 2, "medium": 1})
        self.assertEqual(s_data["overdue"], 2)

        # Mutation invalidates cache -> cached: False
        self.client.patch(
            f"/api/workspaces/{ws_id}/tasks/{t1['id']}",
            headers=self._auth_headers(editor_token),
            json={"status": "done"},
        )
        board_after = self.client.get(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertFalse(board_after["cached"])
        stats_after = self.client.get(
            f"/api/workspaces/{ws_id}/tasks/stats",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(stats_after["overdue"], 1)

    def test_task_soft_delete_restore_and_permanent_delete(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        admin_token = users["admin"]["token"]

        task = self._create_task(editor_token, ws_id, title="Disposable Task")
        self._create_comment(
            editor_token,
            ws_id,
            target_type="task",
            target_id=task["id"],
            body="Comment on task",
        )

        # Restoring active task -> 409
        self.assertEqual(
            self.client.post(
                f"/api/workspaces/{ws_id}/tasks/{task['id']}/restore",
                headers=self._auth_headers(editor_token),
            ).status_code,
            409,
        )

        # Soft-delete
        soft = self.client.delete(
            f"/api/workspaces/{ws_id}/tasks/{task['id']}",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(soft.status_code, 200)
        self.assertTrue(soft.get_json()["trashed"])

        trashed_item = self.client.get(
            f"/api/workspaces/{ws_id}/tasks/{task['id']}",
            headers=self._auth_headers(editor_token),
        ).get_json()["task"]
        self.assertTrue(trashed_item["is_trashed"])
        self.assertEqual(trashed_item["retention_days"], 30)
        self.assertIsNotNone(trashed_item["expires_at"])

        # Editing trashed task -> 409
        self.assertEqual(
            self.client.patch(
                f"/api/workspaces/{ws_id}/tasks/{task['id']}",
                headers=self._auth_headers(editor_token),
                json={"title": "Edit trashed"},
            ).status_code,
            409,
        )

        # Restore
        restored = self.client.post(
            f"/api/workspaces/{ws_id}/tasks/{task['id']}/restore",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(restored.status_code, 200)
        self.assertFalse(restored.get_json()["task"]["is_trashed"])
        self.assertIsNone(restored.get_json()["task"]["expires_at"])

        # Permanent delete: editor 403, admin 200
        self.assertEqual(
            self.client.delete(
                f"/api/workspaces/{ws_id}/tasks/{task['id']}?permanent=true",
                headers=self._auth_headers(editor_token),
            ).status_code,
            403,
        )
        perm = self.client.delete(
            f"/api/workspaces/{ws_id}/tasks/{task['id']}?permanent=true",
            headers=self._auth_headers(admin_token),
        )
        self.assertEqual(perm.status_code, 200)
        self.assertTrue(perm.get_json()["deleted"])
        self.assertEqual(
            self.client.get(
                f"/api/workspaces/{ws_id}/tasks/{task['id']}",
                headers=self._auth_headers(admin_token),
            ).status_code,
            404,
        )


class TestThreadedComments(WorkspaceTestCaseBase):
    """T-11, J5: Threaded Comments, Nesting Limits & Comment RBAC."""

    def test_comments_threading_validation_and_cross_workspace(self):
        ws_id, users = self._setup_team_workspace()
        editor_token = users["editor"]["token"]
        commenter_token = users["commenter"]["token"]

        page = self._create_page(editor_token, ws_id, title="Design Spec")
        task = self._create_task(editor_token, ws_id, title="Implement Spec")

        c1 = self._create_comment(
            commenter_token,
            ws_id,
            target_type="page",
            target_id=page["id"],
            body="Should we add RTO < 5m target?",
        )
        reply = self._create_comment(
            editor_token,
            ws_id,
            target_type="page",
            target_id=page["id"],
            parent_comment_id=c1["id"],
            body="Yes, updated block 3.",
        )
        self.assertEqual(reply["parent_comment_id"], c1["id"])

        # 2-level reply nesting rejected -> 400
        nested_reply = self.client.post(
            f"/api/workspaces/{ws_id}/comments",
            headers=self._auth_headers(commenter_token),
            json={
                "target_type": "page",
                "target_id": page["id"],
                "parent_comment_id": reply["id"],
                "body": "Too deep",
            },
        )
        self.assertEqual(nested_reply.status_code, 400)

        # Reply on mismatched target rejected -> 400
        mismatch = self.client.post(
            f"/api/workspaces/{ws_id}/comments",
            headers=self._auth_headers(commenter_token),
            json={
                "target_type": "task",
                "target_id": task["id"],
                "parent_comment_id": c1["id"],
                "body": "Wrong target",
            },
        )
        self.assertEqual(mismatch.status_code, 400)

        # Cross-workspace target rejected -> 404
        other_ws_id = users["editor"]["personal_ws_id"]
        other_page = self._create_page(editor_token, other_ws_id, title="Private")
        self.assertEqual(
            self.client.post(
                f"/api/workspaces/{ws_id}/comments",
                headers=self._auth_headers(editor_token),
                json={"target_type": "page", "target_id": other_page["id"], "body": "Cross"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/api/workspaces/{ws_id}/comments?target_type=page&target_id={other_page['id']}",
                headers=self._auth_headers(editor_token),
            ).status_code,
            404,
        )

        # Commenting on trashed page or trashed task rejected -> 409
        self.client.delete(
            f"/api/workspaces/{ws_id}/pages/{page['id']}",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(
            self.client.post(
                f"/api/workspaces/{ws_id}/comments",
                headers=self._auth_headers(commenter_token),
                json={"target_type": "page", "target_id": page["id"], "body": "On trashed"},
            ).status_code,
            409,
        )
        self.client.delete(
            f"/api/workspaces/{ws_id}/tasks/{task['id']}",
            headers=self._auth_headers(editor_token),
        )
        self.assertEqual(
            self.client.post(
                f"/api/workspaces/{ws_id}/comments",
                headers=self._auth_headers(commenter_token),
                json={"target_type": "task", "target_id": task["id"], "body": "On trashed task"},
            ).status_code,
            409,
        )

    def test_comment_permissions_across_roles(self):
        ws_id, users = self._setup_team_workspace()
        owner_token = users["owner"]["token"]
        admin_token = users["admin"]["token"]
        editor_token = users["editor"]["token"]
        commenter_token = users["commenter"]["token"]
        viewer_token = users["viewer"]["token"]

        page = self._create_page(editor_token, ws_id, title="RFC")

        # Viewer cannot post (403)
        self.assertEqual(
            self.client.post(
                f"/api/workspaces/{ws_id}/comments",
                headers=self._auth_headers(viewer_token),
                json={"target_type": "page", "target_id": page["id"], "body": "Viewer note"},
            ).status_code,
            403,
        )

        # Commenter creates, edits, resolves own comment
        own = self._create_comment(
            commenter_token,
            ws_id,
            target_type="page",
            target_id=page["id"],
            body="Initial feedback",
        )
        edit_own = self.client.patch(
            f"/api/workspaces/{ws_id}/comments/{own['id']}",
            headers=self._auth_headers(commenter_token),
            json={"body": "Clarified feedback", "is_resolved": True},
        )
        self.assertEqual(edit_own.status_code, 200)
        self.assertTrue(edit_own.get_json()["comment"]["is_resolved"])

        # Editor creates a comment; commenter cannot edit, resolve, or delete editor's comment (403)
        ed_comment = self._create_comment(
            editor_token,
            ws_id,
            target_type="page",
            target_id=page["id"],
            body="Editor note",
        )
        self.assertEqual(
            self.client.patch(
                f"/api/workspaces/{ws_id}/comments/{ed_comment['id']}",
                headers=self._auth_headers(commenter_token),
                json={"body": "Hijack"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/workspaces/{ws_id}/comments/{ed_comment['id']}",
                headers=self._auth_headers(commenter_token),
                json={"is_resolved": True},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/workspaces/{ws_id}/comments/{ed_comment['id']}",
                headers=self._auth_headers(commenter_token),
            ).status_code,
            403,
        )

        # Editor can resolve commenter's comment, cannot edit or delete commenter's comment
        reopen = self.client.patch(
            f"/api/workspaces/{ws_id}/comments/{own['id']}",
            headers=self._auth_headers(editor_token),
            json={"is_resolved": False},
        )
        self.assertEqual(reopen.status_code, 200)
        self.assertFalse(reopen.get_json()["comment"]["is_resolved"])

        self.assertEqual(
            self.client.patch(
                f"/api/workspaces/{ws_id}/comments/{own['id']}",
                headers=self._auth_headers(editor_token),
                json={"body": "Editor edit"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/workspaces/{ws_id}/comments/{own['id']}",
                headers=self._auth_headers(editor_token),
            ).status_code,
            403,
        )

        # Resolved filter check
        resolved_list = self.client.get(
            f"/api/workspaces/{ws_id}/comments?target_type=page&target_id={page['id']}&resolved=false",
            headers=self._auth_headers(viewer_token),
        ).get_json()
        self.assertEqual(len(resolved_list["comments"]), 2)

        # Admin and owner can edit, resolve, and delete any comment
        admin_edit = self.client.patch(
            f"/api/workspaces/{ws_id}/comments/{own['id']}",
            headers=self._auth_headers(admin_token),
            json={"body": "Moderated by admin", "is_resolved": True},
        )
        self.assertEqual(admin_edit.status_code, 200)
        self.assertTrue(admin_edit.get_json()["comment"]["is_resolved"])

        owner_del = self.client.delete(
            f"/api/workspaces/{ws_id}/comments/{own['id']}",
            headers=self._auth_headers(owner_token),
        )
        self.assertEqual(owner_del.status_code, 200)
        admin_del = self.client.delete(
            f"/api/workspaces/{ws_id}/comments/{ed_comment['id']}",
            headers=self._auth_headers(admin_token),
        )
        self.assertEqual(admin_del.status_code, 200)


class TestFiveRolePermissionMatrix(WorkspaceTestCaseBase):
    """Complete 5-role + outsider permission matrix sweep across all endpoints."""

    def test_five_role_matrix(self):
        ws_id, users = self._setup_team_workspace()
        owner_token = users["owner"]["token"]

        page = self._create_page(owner_token, ws_id, title="Seed Page")
        task = self._create_task(owner_token, ws_id, title="Seed Task")

        matrix = [
            (
                "owner",
                {
                    "ws_patch": 200, "invite": 201, "write_content": 201,
                    "edit_content": 200, "soft_del": 200, "perm_del": 200,
                    "comment": 201, "ws_del": 200,
                },
            ),
            (
                "admin",
                {
                    "ws_patch": 200, "invite": 201, "write_content": 201,
                    "edit_content": 200, "soft_del": 200, "perm_del": 200,
                    "comment": 201, "ws_del": 403,
                },
            ),
            (
                "editor",
                {
                    "ws_patch": 403, "invite": 403, "write_content": 201,
                    "edit_content": 200, "soft_del": 200, "perm_del": 403,
                    "comment": 201, "ws_del": 403,
                },
            ),
            (
                "commenter",
                {
                    "ws_patch": 403, "invite": 403, "write_content": 403,
                    "edit_content": 403, "soft_del": 403, "perm_del": 403,
                    "comment": 201, "ws_del": 403,
                },
            ),
            (
                "viewer",
                {
                    "ws_patch": 403, "invite": 403, "write_content": 403,
                    "edit_content": 403, "soft_del": 403, "perm_del": 403,
                    "comment": 403, "ws_del": 403,
                },
            ),
            (
                "outsider",
                {
                    "ws_patch": 403, "invite": 403, "write_content": 403,
                    "edit_content": 403, "soft_del": 403, "perm_del": 403,
                    "comment": 403, "ws_del": 403,
                },
            ),
        ]

        # Test read operations for all 5 roles + outsider
        for role, expected in matrix:
            token = users[role]["token"]
            read_expected = 403 if role == "outsider" else 200
            with self.subTest(role=role, op="reads"):
                for path in (
                    f"/api/workspaces/{ws_id}",
                    f"/api/workspaces/{ws_id}/pages",
                    f"/api/workspaces/{ws_id}/pages/{page['id']}",
                    f"/api/workspaces/{ws_id}/pages?trashed=true",
                    f"/api/workspaces/{ws_id}/tasks",
                    f"/api/workspaces/{ws_id}/tasks/stats",
                    f"/api/workspaces/{ws_id}/tasks/{task['id']}",
                    f"/api/workspaces/{ws_id}/comments?target_type=page&target_id={page['id']}",
                ):
                    self.assertEqual(
                        self.client.get(path, headers=self._auth_headers(token)).status_code,
                        read_expected,
                        f"GET {path} for {role}",
                    )

        # Test write, invite, comment, soft/permanent delete operations (non-owner delete first)
        for idx, (role, expected) in enumerate(matrix):
            token = users[role]["token"]
            with self.subTest(role=role, op="writes"):
                self.assertEqual(
                    self.client.patch(
                        f"/api/workspaces/{ws_id}",
                        headers=self._auth_headers(token),
                        json={"name": f"Platform {role}"},
                    ).status_code,
                    expected["ws_patch"],
                )

                invitee = self._register(f"inv{idx}", f"inv{idx}@example.com")
                self.assertEqual(
                    self.client.post(
                        f"/api/workspaces/{ws_id}/members",
                        headers=self._auth_headers(token),
                        json={"email": invitee["user"]["email"], "role": "viewer"},
                    ).status_code,
                    expected["invite"],
                )

                p_resp = self.client.post(
                    f"/api/workspaces/{ws_id}/pages",
                    headers=self._auth_headers(token),
                    json={"title": f"Page by {role}"},
                )
                self.assertEqual(p_resp.status_code, expected["write_content"])
                target_page_id = p_resp.get_json()["page"]["id"] if p_resp.status_code == 201 else page["id"]

                self.assertEqual(
                    self.client.patch(
                        f"/api/workspaces/{ws_id}/pages/{target_page_id}",
                        headers=self._auth_headers(token),
                        json={"title": f"Updated by {role}"},
                    ).status_code,
                    expected["edit_content"],
                )

                t_resp = self.client.post(
                    f"/api/workspaces/{ws_id}/tasks",
                    headers=self._auth_headers(token),
                    json={"title": f"Task by {role}"},
                )
                self.assertEqual(t_resp.status_code, expected["write_content"])
                target_task_id = t_resp.get_json()["task"]["id"] if t_resp.status_code == 201 else task["id"]

                self.assertEqual(
                    self.client.patch(
                        f"/api/workspaces/{ws_id}/tasks/{target_task_id}",
                        headers=self._auth_headers(token),
                        json={"status": "in_progress"},
                    ).status_code,
                    expected["edit_content"],
                )

                self.assertEqual(
                    self.client.post(
                        f"/api/workspaces/{ws_id}/comments",
                        headers=self._auth_headers(token),
                        json={"target_type": "page", "target_id": page["id"], "body": f"By {role}"},
                    ).status_code,
                    expected["comment"],
                )

                self.assertEqual(
                    self.client.delete(
                        f"/api/workspaces/{ws_id}/pages/{target_page_id}",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["soft_del"],
                )
                self.assertEqual(
                    self.client.post(
                        f"/api/workspaces/{ws_id}/pages/{target_page_id}/restore",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["edit_content"],
                )
                self.assertEqual(
                    self.client.delete(
                        f"/api/workspaces/{ws_id}/pages/{target_page_id}?permanent=true",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["perm_del"],
                )
                self.assertEqual(
                    self.client.delete(
                        f"/api/workspaces/{ws_id}/tasks/{target_task_id}",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["soft_del"],
                )
                self.assertEqual(
                    self.client.post(
                        f"/api/workspaces/{ws_id}/tasks/{target_task_id}/restore",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["edit_content"],
                )
                self.assertEqual(
                    self.client.delete(
                        f"/api/workspaces/{ws_id}/tasks/{target_task_id}?permanent=true",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["perm_del"],
                )

        # Workspace delete: non-owners 403, owner 200 last
        for role, expected in reversed(matrix):
            token = users[role]["token"]
            with self.subTest(role=role, op="ws_delete"):
                self.assertEqual(
                    self.client.delete(
                        f"/api/workspaces/{ws_id}",
                        headers=self._auth_headers(token),
                    ).status_code,
                    expected["ws_del"],
                )


class TestConcurrencyRegressions(unittest.TestCase):
    """Gate-2 regression tests for CAS optimistic locking and concurrent unique constraints."""

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp_dir.name, "test.db")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": f"sqlite:///{self.db_path}",
                "REDIS_URL": "",
                "JWT_SECRET": "test-secret-key-at-least-32-bytes-long",
                "JWT_EXPIRES_SECONDS": 3600,
                "RATE_LIMIT_AUTH_PER_MIN": 1000,
                "RATE_LIMIT_API_PER_MIN": 1000,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self._tmp_dir.cleanup()

    def _auth_headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def _register(self, username: str, email: str, password: str = "secret123") -> dict:
        resp = self.client.post(
            "/api/auth/register",
            json={"username": username, "email": email, "password": password},
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()

    def _run_concurrent(self, count: int, fn) -> list[tuple[int, dict]]:
        barrier = threading.Barrier(count)

        def worker(idx: int) -> tuple[int, dict]:
            client = self.app.test_client()
            barrier.wait(timeout=10)
            resp = fn(idx, client)
            return resp.status_code, resp.get_json()

        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(worker, idx) for idx in range(count)]
            return [f.result(timeout=20) for f in futures]

    def test_concurrent_page_patch_optimistic_cas(self):
        reg = self._register("pagecas", "pagecas@example.com")
        token = reg["access_token"]
        ws_id = reg["default_workspace"]["id"]
        created = self.client.post(
            f"/api/workspaces/{ws_id}/pages",
            headers=self._auth_headers(token),
            json={"title": "Initial Page"},
        )
        self.assertEqual(created.status_code, 201)
        page = created.get_json()["page"]
        expected_ts = page["updated_at"]

        results = self._run_concurrent(
            8,
            lambda idx, c: c.patch(
                f"/api/workspaces/{ws_id}/pages/{page['id']}",
                headers=self._auth_headers(token),
                json={
                    "title": f"Concurrent Edit {idx}",
                    "expected_updated_at": expected_ts,
                },
            ),
        )

        winners = [body for status, body in results if status == 200]
        conflicts = [body for status, body in results if status == 409]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(conflicts), 7, results)

        winner_ts = winners[0]["page"]["updated_at"]
        self.assertNotEqual(winner_ts, expected_ts)
        for body in conflicts:
            self.assertEqual(body["error"]["code"], "stale_revision")
            self.assertEqual(body["error"]["details"]["current_updated_at"], winner_ts)

    def test_concurrent_task_patch_optimistic_cas(self):
        reg = self._register("taskcas", "taskcas@example.com")
        token = reg["access_token"]
        ws_id = reg["default_workspace"]["id"]
        created = self.client.post(
            f"/api/workspaces/{ws_id}/tasks",
            headers=self._auth_headers(token),
            json={"title": "Initial Task"},
        )
        self.assertEqual(created.status_code, 201)
        task = created.get_json()["task"]
        expected_ts = task["updated_at"]

        results = self._run_concurrent(
            8,
            lambda idx, c: c.patch(
                f"/api/workspaces/{ws_id}/tasks/{task['id']}",
                headers=self._auth_headers(token),
                json={
                    "title": f"Concurrent Task {idx}",
                    "expected_updated_at": expected_ts,
                },
            ),
        )

        winners = [body for status, body in results if status == 200]
        conflicts = [body for status, body in results if status == 409]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(conflicts), 7, results)

        winner_ts = winners[0]["task"]["updated_at"]
        self.assertNotEqual(winner_ts, expected_ts)
        for body in conflicts:
            self.assertEqual(body["error"]["code"], "stale_revision")
            self.assertEqual(body["error"]["details"]["current_updated_at"], winner_ts)

    def test_concurrent_duplicate_register_conflict(self):
        results = self._run_concurrent(
            6,
            lambda _idx, c: c.post(
                "/api/auth/register",
                json={
                    "username": "raceuser",
                    "email": "raceuser@example.com",
                    "password": "secret123",
                },
            ),
        )

        created = [body for status, body in results if status == 201]
        conflicts = [body for status, body in results if status == 409]
        self.assertEqual(len(created), 1, results)
        self.assertEqual(len(conflicts), 5, results)
        for body in conflicts:
            self.assertEqual(body["error"]["code"], "conflict")

    def test_concurrent_workspace_auto_slug_resolution(self):
        reg = self._register("slugowner", "slugowner@example.com")
        token = reg["access_token"]

        results = self._run_concurrent(
            6,
            lambda _idx, c: c.post(
                "/api/workspaces",
                headers=self._auth_headers(token),
                json={"name": "Shared Team Space"},
            ),
        )

        statuses = [status for status, _body in results]
        self.assertEqual(statuses, [201] * 6, results)
        slugs = [body["workspace"]["slug"] for _status, body in results]
        self.assertEqual(len(set(slugs)), 6, slugs)

    def test_concurrent_workspace_explicit_slug_conflict(self):
        reg = self._register("expslug", "expslug@example.com")
        token = reg["access_token"]

        results = self._run_concurrent(
            6,
            lambda idx, c: c.post(
                "/api/workspaces",
                headers=self._auth_headers(token),
                json={"name": f"Workspace {idx}", "slug": "unique-explicit-slug"},
            ),
        )

        created = [body for status, body in results if status == 201]
        conflicts = [body for status, body in results if status == 409]
        self.assertEqual(len(created), 1, results)
        self.assertEqual(len(conflicts), 5, results)
        for body in conflicts:
            self.assertEqual(body["error"]["code"], "conflict")

    def test_concurrent_duplicate_member_invite_conflict(self):
        owner = self._register("invowner", "invowner@example.com")
        invitee = self._register("targetuser", "targetuser@example.com")
        token = owner["access_token"]
        ws_id = owner["default_workspace"]["id"]

        results = self._run_concurrent(
            6,
            lambda _idx, c: c.post(
                f"/api/workspaces/{ws_id}/members",
                headers=self._auth_headers(token),
                json={"email": invitee["user"]["email"], "role": "editor"},
            ),
        )

        created = [body for status, body in results if status == 201]
        conflicts = [body for status, body in results if status == 409]
        self.assertEqual(len(created), 1, results)
        self.assertEqual(len(conflicts), 5, results)
        for body in conflicts:
            self.assertEqual(body["error"]["code"], "conflict")


class TestPageJsonBoundaryRegressions(WorkspaceTestCaseBase):
    """Gate-2 regression test for rejecting non-standard JSON NaN/Infinity in page blocks."""

    def test_page_blocks_reject_nan_and_infinity_json(self):
        reg = self._register("nanuser", "nanuser@example.com")
        token = reg["access_token"]
        ws_id = reg["default_workspace"]["id"]
        page = self._create_page(token, ws_id, title="Valid Page")

        invalid_payloads = [
            '{"title": "NaN Page", "blocks": [{"id": "b1", "type": "paragraph", "content": {"score": NaN}}]}',
            '{"title": "Inf Page", "blocks": [{"id": "b1", "type": "paragraph", "content": {"score": Infinity}}]}',
            '{"title": "NegInf Page", "blocks": [{"id": "b1", "type": "paragraph", "content": {"score": -Infinity}}]}',
        ]
        for raw_body in invalid_payloads:
            with self.subTest(method="POST", raw_body=raw_body):
                resp = self.client.post(
                    f"/api/workspaces/{ws_id}/pages",
                    headers=self._auth_headers(token),
                    data=raw_body,
                    content_type="application/json",
                )
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.get_json()["error"]["code"], "validation_error")

            with self.subTest(method="PATCH", raw_body=raw_body):
                resp = self.client.patch(
                    f"/api/workspaces/{ws_id}/pages/{page['id']}",
                    headers=self._auth_headers(token),
                    data=raw_body,
                    content_type="application/json",
                )
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.get_json()["error"]["code"], "validation_error")


if __name__ == "__main__":
    unittest.main()
