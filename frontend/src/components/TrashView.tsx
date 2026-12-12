import { useEffect, useState } from "react";
import { ApiError, api } from "../api";
import type { PageItem, TaskItem, WorkspaceRole } from "../types";

interface TrashViewProps {
  workspaceId: number;
  role: WorkspaceRole;
  onRestored: () => Promise<void>;
}

const CAN_RESTORE = new Set<WorkspaceRole>(["owner", "admin", "editor"]);
const CAN_PURGE = new Set<WorkspaceRole>(["owner", "admin"]);

export function TrashView({ workspaceId, role, onRestored }: TrashViewProps) {
  const [filter, setFilter] = useState<"all" | "pages" | "tasks">("all");
  const [pages, setPages] = useState<PageItem[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const canRestore = CAN_RESTORE.has(role);
  const canPurge = CAN_PURGE.has(role);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [pRes, tRes] = await Promise.all([
        api.listPages(workspaceId, { trashed: true }),
        api.listTasks(workspaceId, { trashed: true }),
      ]);
      setPages(pRes.data.pages);
      setTasks(tRes.data.tasks);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load Trash");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, [workspaceId]);

  async function restorePage(id: number) {
    try {
      await api.restorePage(workspaceId, id);
      await load();
      await onRestored();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Restore failed");
    }
  }

  async function purgePage(id: number) {
    try {
      await api.deletePage(workspaceId, id, true);
      await load();
      await onRestored();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Permanent delete failed");
    }
  }

  async function restoreTask(id: number) {
    try {
      await api.restoreTask(workspaceId, id);
      await load();
      await onRestored();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Restore failed");
    }
  }

  async function purgeTask(id: number) {
    try {
      await api.deleteTask(workspaceId, id, true);
      await load();
      await onRestored();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Permanent delete failed");
    }
  }

  const showPages = filter === "all" || filter === "pages";
  const showTasks = filter === "all" || filter === "tasks";
  const empty =
    (!showPages || pages.length === 0) && (!showTasks || tasks.length === 0);

  return (
    <div className="page-container">
      <div className="toolbar">
        <div>
          <h2 style={{ margin: 0 }}>Trash</h2>
          <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-muted)" }}>
            Items in Trash are retained for 30 days before permanent deletion.
          </p>
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <button
            type="button"
            className={filter === "all" ? "btn-primary" : "btn-secondary"}
            onClick={() => setFilter("all")}
          >
            All
          </button>
          <button
            type="button"
            className={filter === "pages" ? "btn-primary" : "btn-secondary"}
            onClick={() => setFilter("pages")}
          >
            Pages ({pages.length})
          </button>
          <button
            type="button"
            className={filter === "tasks" ? "btn-primary" : "btn-secondary"}
            onClick={() => setFilter("tasks")}
          >
            Tasks ({tasks.length})
          </button>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <p style={{ color: "var(--text-muted)" }}>Loading Trash...</p>
      ) : empty ? (
        <div className="empty-state">Trash is empty.</div>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>Item</th>
              <th>Type</th>
              <th>Expires</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {showPages &&
              pages.map((p) => (
                <tr key={`page-${p.id}`}>
                  <td>
                    {p.icon || "📄"} <strong>{p.title}</strong>
                  </td>
                  <td>
                    <span className="badge">Page</span>
                  </td>
                  <td>{p.expires_at ? p.expires_at.slice(0, 10) : "30 days"}</td>
                  <td style={{ display: "flex", gap: 6 }}>
                    {canRestore && (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => void restorePage(p.id)}
                      >
                        Restore
                      </button>
                    )}
                    {canPurge && (
                      <button
                        type="button"
                        className="btn-danger"
                        onClick={() => void purgePage(p.id)}
                      >
                        Delete Forever
                      </button>
                    )}
                  </td>
                </tr>
              ))}

            {showTasks &&
              tasks.map((t) => (
                <tr key={`task-${t.id}`}>
                  <td>
                    ☑ <strong>{t.title}</strong>
                  </td>
                  <td>
                    <span className="badge">Task</span>
                  </td>
                  <td>{t.expires_at ? t.expires_at.slice(0, 10) : "30 days"}</td>
                  <td style={{ display: "flex", gap: 6 }}>
                    {canRestore && (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => void restoreTask(t.id)}
                      >
                        Restore
                      </button>
                    )}
                    {canPurge && (
                      <button
                        type="button"
                        className="btn-danger"
                        onClick={() => void purgeTask(t.id)}
                      >
                        Delete Forever
                      </button>
                    )}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
