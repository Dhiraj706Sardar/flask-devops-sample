import { FormEvent, useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../api";
import type {
  PageItem,
  TaskItem,
  TaskPriority,
  TaskStats,
  TaskStatus,
  WorkspaceMember,
  WorkspaceRole,
} from "../types";

interface TasksHubProps {
  workspaceId: number;
  role: WorkspaceRole;
  members: WorkspaceMember[];
  pages: PageItem[];
  initialPageId?: number | null;
  onOpenComments: (task: TaskItem) => void;
}

const CAN_EDIT = new Set<WorkspaceRole>(["owner", "admin", "editor"]);
const STATUS_COLUMNS: { key: TaskStatus; label: string }[] = [
  { key: "todo", label: "To Do" },
  { key: "in_progress", label: "In Progress" },
  { key: "done", label: "Done" },
];

export function TasksHub({
  workspaceId,
  role,
  members,
  pages,
  initialPageId,
  onOpenComments,
}: TasksHubProps) {
  const [view, setView] = useState<"list" | "board" | "calendar">("board");
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [stats, setStats] = useState<TaskStats | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [assigneeFilter, setAssigneeFilter] = useState("");
  const [pageFilter, setPageFilter] = useState(initialPageId ? String(initialPageId) : "");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [showCreate, setShowCreate] = useState(Boolean(initialPageId));
  const [newTitle, setNewTitle] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newPriority, setNewPriority] = useState<TaskPriority>("medium");
  const [newDue, setNewDue] = useState("");
  const [newAssignee, setNewAssignee] = useState("");
  const [newPage, setNewPage] = useState(initialPageId ? String(initialPageId) : "");
  const [newTags, setNewTags] = useState("");
  const [dragTaskId, setDragTaskId] = useState<number | null>(null);

  const canEdit = CAN_EDIT.has(role);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [tasksRes, statsRes] = await Promise.all([
        api.listTasks(workspaceId, {
          status: statusFilter || undefined,
          priority: priorityFilter || undefined,
          assignee_id: assigneeFilter || undefined,
          page_id: pageFilter || undefined,
          trashed: false,
        }),
        api.taskStats(workspaceId),
      ]);
      setTasks(tasksRes.data.tasks);
      setStats(statsRes.data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load tasks");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, [workspaceId, statusFilter, priorityFilter, assigneeFilter, pageFilter]);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    if (!newTitle.trim() || !canEdit) return;
    setError(null);
    try {
      const tags = newTags
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean);
      await api.createTask(workspaceId, {
        title: newTitle.trim(),
        description: newDesc.trim(),
        priority: newPriority,
        due_date: newDue || null,
        assignee_id: newAssignee ? Number(newAssignee) : null,
        page_id: newPage ? Number(newPage) : null,
        tags,
      });
      setNewTitle("");
      setNewDesc("");
      setNewTags("");
      setShowCreate(false);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create task");
    }
  }

  async function moveTask(task: TaskItem, nextStatus: TaskStatus, nextPosition = 0) {
    if (!canEdit) return;
    const prevTasks = tasks;
    setTasks((cur) =>
      cur.map((t) =>
        t.id === task.id ? { ...t, status: nextStatus, position: nextPosition } : t,
      ),
    );
    try {
      await api.updateTask(workspaceId, task.id, {
        status: nextStatus,
        position: nextPosition,
      });
      const statsRes = await api.taskStats(workspaceId);
      setStats(statsRes.data);
    } catch (err) {
      setTasks(prevTasks);
      setError(err instanceof ApiError ? err.message : "Failed to move task");
    }
  }

  async function trashTask(taskId: number) {
    if (!canEdit) return;
    try {
      await api.deleteTask(workspaceId, taskId, false);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to trash task");
    }
  }

  const memberName = (id: number | null) => {
    if (!id) return "Unassigned";
    return `@${members.find((m) => m.user_id === id)?.username || `user-${id}`}`;
  };

  const pageTitle = (id: number | null) => {
    if (!id) return null;
    const found = pages.find((p) => p.id === id);
    return found ? `${found.icon || "📄"} ${found.title}` : `Page #${id}`;
  };

  const calendarDays = useMemo(() => {
    const now = new Date();
    const year = now.getFullYear();
    const month = now.getMonth();
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    return Array.from({ length: daysInMonth }, (_, i) => {
      const day = String(i + 1).padStart(2, "0");
      const m = String(month + 1).padStart(2, "0");
      return `${year}-${m}-${day}`;
    });
  }, []);

  return (
    <div>
      <div className="toolbar">
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Tasks Hub</h2>
          {stats && (
            <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
              Total: {stats.total} · Overdue: {stats.overdue}
            </span>
          )}
        </div>
        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <button
            type="button"
            className={view === "list" ? "btn-primary" : "btn-secondary"}
            onClick={() => setView("list")}
          >
            List
          </button>
          <button
            type="button"
            className={view === "board" ? "btn-primary" : "btn-secondary"}
            onClick={() => setView("board")}
          >
            Board
          </button>
          <button
            type="button"
            className={view === "calendar" ? "btn-primary" : "btn-secondary"}
            onClick={() => setView("calendar")}
          >
            Calendar
          </button>
          {canEdit && (
            <button
              type="button"
              className="btn-primary"
              onClick={() => setShowCreate((v) => !v)}
            >
              {showCreate ? "Close" : "+ New Task"}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          <span>{error}</span>
        </div>
      )}

      {/* Filters */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 16 }}>
        <select
          className="select"
          style={{ width: 140 }}
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
        >
          <option value="">All Statuses</option>
          <option value="todo">To Do</option>
          <option value="in_progress">In Progress</option>
          <option value="done">Done</option>
        </select>
        <select
          className="select"
          style={{ width: 140 }}
          value={priorityFilter}
          onChange={(e) => setPriorityFilter(e.target.value)}
        >
          <option value="">All Priorities</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
        <select
          className="select"
          style={{ width: 160 }}
          value={assigneeFilter}
          onChange={(e) => setAssigneeFilter(e.target.value)}
        >
          <option value="">All Assignees</option>
          {members.map((m) => (
            <option key={m.user_id} value={m.user_id}>
              @{m.username}
            </option>
          ))}
        </select>
        <select
          className="select"
          style={{ width: 180 }}
          value={pageFilter}
          onChange={(e) => setPageFilter(e.target.value)}
        >
          <option value="">All Pages</option>
          {pages.map((p) => (
            <option key={p.id} value={p.id}>
              {p.icon || "📄"} {p.title}
            </option>
          ))}
        </select>
      </div>

      {/* Create Form */}
      {showCreate && canEdit && (
        <form
          onSubmit={handleCreate}
          style={{
            background: "var(--bg-sidebar)",
            border: "1px solid var(--border)",
            borderRadius: 10,
            padding: 14,
            marginBottom: 18,
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: 10,
          }}
        >
          <input
            className="input"
            required
            placeholder="Task title..."
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
          />
          <input
            className="input"
            placeholder="Description (optional)"
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
          />
          <select
            className="select"
            value={newPriority}
            onChange={(e) => setNewPriority(e.target.value as TaskPriority)}
          >
            <option value="low">Priority: Low</option>
            <option value="medium">Priority: Medium</option>
            <option value="high">Priority: High</option>
          </select>
          <input
            className="input"
            type="date"
            value={newDue}
            onChange={(e) => setNewDue(e.target.value)}
          />
          <select
            className="select"
            value={newAssignee}
            onChange={(e) => setNewAssignee(e.target.value)}
          >
            <option value="">Unassigned</option>
            {members.map((m) => (
              <option key={m.user_id} value={m.user_id}>
                @{m.username}
              </option>
            ))}
          </select>
          <select
            className="select"
            value={newPage}
            onChange={(e) => setNewPage(e.target.value)}
          >
            <option value="">No linked page</option>
            {pages.map((p) => (
              <option key={p.id} value={p.id}>
                {p.icon || "📄"} {p.title}
              </option>
            ))}
          </select>
          <input
            className="input"
            placeholder="Tags (comma-separated)"
            value={newTags}
            onChange={(e) => setNewTags(e.target.value)}
          />
          <button type="submit" className="btn-primary">
            Create Task
          </button>
        </form>
      )}

      {loading ? (
        <p style={{ color: "var(--text-muted)" }}>Loading tasks...</p>
      ) : view === "board" ? (
        <div className="kanban-grid">
          {STATUS_COLUMNS.map((col) => {
            const colTasks = tasks.filter((t) => t.status === col.key);
            return (
              <div
                key={col.key}
                className="kanban-col"
                onDragOver={(e) => {
                  if (canEdit) e.preventDefault();
                }}
                onDrop={() => {
                  const target = tasks.find((t) => t.id === dragTaskId);
                  if (target && target.status !== col.key) {
                    void moveTask(target, col.key, 0);
                  }
                  setDragTaskId(null);
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 600 }}>
                  <span>{col.label}</span>
                  <span className="badge">{colTasks.length}</span>
                </div>
                {colTasks.length === 0 ? (
                  <p style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 14 }}>
                    Drop tasks here
                  </p>
                ) : (
                  colTasks.map((t) => (
                    <div
                      key={t.id}
                      className="kanban-card"
                      draggable={canEdit}
                      onDragStart={() => setDragTaskId(t.id)}
                    >
                      <div style={{ fontWeight: 600, marginBottom: 6 }}>{t.title}</div>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginBottom: 8 }}>
                        <span className={`badge badge-${t.priority}`}>{t.priority}</span>
                        {t.tags.map((tag) => (
                          <span key={tag} className="badge badge-accent">
                            {tag}
                          </span>
                        ))}
                      </div>
                      <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 8 }}>
                        {memberName(t.assignee_id)}
                        {t.due_date ? ` · Due ${t.due_date}` : ""}
                        {pageTitle(t.page_id) ? ` · ${pageTitle(t.page_id)}` : ""}
                      </div>
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 4 }}>
                        <button type="button" onClick={() => onOpenComments(t)}>
                          💬
                        </button>
                        {canEdit && (
                          <div style={{ display: "flex", gap: 4 }}>
                            {col.key !== "done" && (
                              <button
                                type="button"
                                onClick={() =>
                                  void moveTask(
                                    t,
                                    col.key === "todo" ? "in_progress" : "done",
                                    0,
                                  )
                                }
                              >
                                →
                              </button>
                            )}
                            <button
                              type="button"
                              style={{ color: "var(--danger)" }}
                              onClick={() => void trashTask(t.id)}
                            >
                              🗑
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  ))
                )}
              </div>
            );
          })}
        </div>
      ) : view === "list" ? (
        tasks.length === 0 ? (
          <div className="empty-state">No tasks match the current filters.</div>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Status</th>
                <th>Priority</th>
                <th>Assignee</th>
                <th>Due Date</th>
                <th>Page</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id}>
                  <td>
                    <strong>{t.title}</strong>
                  </td>
                  <td>
                    <select
                      className="select"
                      style={{ width: 130 }}
                      disabled={!canEdit}
                      value={t.status}
                      onChange={(e) => void moveTask(t, e.target.value as TaskStatus, t.position)}
                    >
                      <option value="todo">To Do</option>
                      <option value="in_progress">In Progress</option>
                      <option value="done">Done</option>
                    </select>
                  </td>
                  <td>
                    <span className={`badge badge-${t.priority}`}>{t.priority}</span>
                  </td>
                  <td>{memberName(t.assignee_id)}</td>
                  <td>{t.due_date || "—"}</td>
                  <td>{pageTitle(t.page_id) || "—"}</td>
                  <td>
                    <button type="button" onClick={() => onOpenComments(t)}>
                      💬
                    </button>
                    {canEdit && (
                      <button
                        type="button"
                        style={{ color: "var(--danger)" }}
                        onClick={() => void trashTask(t.id)}
                      >
                        Trash
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )
      ) : (
        <div>
          <div className="calendar-grid">
            {calendarDays.map((dayStr) => {
              const dayTasks = tasks.filter((t) => t.due_date?.startsWith(dayStr));
              return (
                <div key={dayStr} className="calendar-cell">
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>{dayStr.slice(8)}</div>
                  {dayTasks.map((t) => (
                    <div
                      key={t.id}
                      className="badge badge-accent"
                      style={{
                        display: "block",
                        marginBottom: 3,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                      title={t.title}
                    >
                      {t.title}
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
          <div style={{ marginTop: 16 }}>
            <h4 style={{ margin: "0 0 8px" }}>
              Unscheduled Tasks ({tasks.filter((t) => !t.due_date).length})
            </h4>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {tasks
                .filter((t) => !t.due_date)
                .map((t) => (
                  <span key={t.id} className="badge">
                    {t.title}
                  </span>
                ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
