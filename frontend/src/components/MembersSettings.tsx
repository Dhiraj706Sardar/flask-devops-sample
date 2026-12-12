import { FormEvent, useState } from "react";
import { ApiError, api } from "../api";
import type { Workspace, WorkspaceMember, WorkspaceRole } from "../types";

interface MembersSettingsProps {
  workspace: Workspace;
  currentUserId: number;
  currentRole: WorkspaceRole;
  members: WorkspaceMember[];
  onRefresh: () => Promise<void>;
  onLeftWorkspace: () => Promise<void>;
}

const IS_ADMIN = new Set<WorkspaceRole>(["owner", "admin"]);

export function MembersSettings({
  workspace,
  currentUserId,
  currentRole,
  members,
  onRefresh,
  onLeftWorkspace,
}: MembersSettingsProps) {
  const [identifier, setIdentifier] = useState("");
  const [inviteRole, setInviteRole] = useState<WorkspaceRole>("editor");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const canManage = IS_ADMIN.has(currentRole);
  const ownerCount = members.filter((m) => m.role === "owner").length;

  async function handleInvite(e: FormEvent) {
    e.preventDefault();
    if (!identifier.trim()) return;
    setError(null);
    setBusy(true);
    try {
      await api.inviteMember(workspace.id, identifier.trim(), inviteRole);
      setIdentifier("");
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to invite member");
    } finally {
      setBusy(false);
    }
  }

  async function handleRoleChange(userId: number, nextRole: WorkspaceRole) {
    setError(null);
    try {
      await api.updateMemberRole(workspace.id, userId, nextRole);
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update role");
    }
  }

  async function handleRemove(userId: number) {
    setError(null);
    try {
      await api.removeMember(workspace.id, userId);
      if (userId === currentUserId) {
        await onLeftWorkspace();
      } else {
        await onRefresh();
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to remove member");
    }
  }

  return (
    <div className="page-container">
      <h2 style={{ marginTop: 0 }}>Workspace Settings · {workspace.name}</h2>
      <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
        Slug: <code>{workspace.slug}</code> · Your role:{" "}
        <span className="badge badge-accent">{currentRole}</span>
      </p>

      {error && (
        <div className="alert alert-error" role="alert">
          <span>{error}</span>
        </div>
      )}

      {canManage && (
        <form
          onSubmit={handleInvite}
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: 8,
            background: "var(--bg-sidebar)",
            border: "1px solid var(--border)",
            borderRadius: 10,
            padding: 14,
            marginBottom: 22,
          }}
        >
          <input
            className="input"
            style={{ flex: "1 1 220px" }}
            placeholder="Invite existing user by email or username..."
            value={identifier}
            onChange={(e) => setIdentifier(e.target.value)}
            required
          />
          <select
            className="select"
            style={{ width: 140 }}
            value={inviteRole}
            onChange={(e) => setInviteRole(e.target.value as WorkspaceRole)}
          >
            <option value="admin">admin</option>
            <option value="editor">editor</option>
            <option value="commenter">commenter</option>
            <option value="viewer">viewer</option>
          </select>
          <button type="submit" className="btn-primary" disabled={busy}>
            {busy ? "Inviting..." : "Add Member"}
          </button>
        </form>
      )}

      <table className="data-table">
        <thead>
          <tr>
            <th>User</th>
            <th>Email</th>
            <th>Role</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {members.map((m) => {
            const isSoleOwner = m.role === "owner" && ownerCount <= 1;
            const isSelf = m.user_id === currentUserId;
            return (
              <tr key={m.user_id}>
                <td>
                  <strong>@{m.username}</strong> {isSelf && <span className="badge">You</span>}
                </td>
                <td>{m.email}</td>
                <td>
                  {canManage && !isSoleOwner ? (
                    <select
                      className="select"
                      style={{ width: 130 }}
                      value={m.role}
                      onChange={(e) =>
                        void handleRoleChange(m.user_id, e.target.value as WorkspaceRole)
                      }
                    >
                      {currentRole === "owner" && <option value="owner">owner</option>}
                      <option value="admin">admin</option>
                      <option value="editor">editor</option>
                      <option value="commenter">commenter</option>
                      <option value="viewer">viewer</option>
                    </select>
                  ) : (
                    <span className="badge">{m.role}</span>
                  )}
                </td>
                <td>
                  {isSoleOwner ? (
                    <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      Sole Owner Locked
                    </span>
                  ) : canManage || isSelf ? (
                    <button
                      type="button"
                      className="btn-danger"
                      onClick={() => void handleRemove(m.user_id)}
                    >
                      {isSelf ? "Leave" : "Remove"}
                    </button>
                  ) : (
                    "—"
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
