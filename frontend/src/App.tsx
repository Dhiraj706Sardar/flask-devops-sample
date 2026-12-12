import { FormEvent, useEffect, useMemo, useState } from "react";
import { ApiError, api, getStoredToken, setStoredToken } from "./api";
import { AuthScreen } from "./components/AuthScreen";
import { CommentsDrawer } from "./components/CommentsDrawer";
import { MembersSettings } from "./components/MembersSettings";
import { PageEditor } from "./components/PageEditor";
import { TasksHub } from "./components/TasksHub";
import { TrashView } from "./components/TrashView";
import type { PageItem, TaskItem, User, Workspace, WorkspaceMember, WorkspaceRole } from "./types";

type ActiveView =
  | { kind: "page"; pageId: number }
  | { kind: "tasks"; initialPageId?: number | null }
  | { kind: "members" }
  | { kind: "trash" };

const CAN_EDIT = new Set<WorkspaceRole>(["owner", "admin", "editor"]);

export function App() {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem("workspace_core_theme");
    return saved === "dark" ? "dark" : "light";
  });

  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(true);

  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [activeWsId, setActiveWsId] = useState<number | null>(null);
  const [activeRole, setActiveRole] = useState<WorkspaceRole>("viewer");
  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [pages, setPages] = useState<PageItem[]>([]);
  const [expandedPages, setExpandedPages] = useState<Record<number, boolean>>({});
  const [activeView, setActiveView] = useState<ActiveView>({ kind: "tasks" });
  const [commentsTarget, setCommentsTarget] = useState<{
    type: "page" | "task";
    id: number;
    title: string;
  } | null>(null);

  const [creatingWs, setCreatingWs] = useState(false);
  const [newWsName, setNewWsName] = useState("");
  const [globalError, setGlobalError] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("workspace_core_theme", theme);
  }, [theme]);

  useEffect(() => {
    const token = getStoredToken();
    if (!token) {
      setBooting(false);
      return;
    }
    api
      .me()
      .then(({ data }) => {
        setUser(data.user);
        return loadWorkspaces();
      })
      .catch(() => {
        setStoredToken(null);
      })
      .finally(() => setBooting(false));
  }, []);

  async function loadWorkspaces(preferredWsId?: number) {
    const { data } = await api.listWorkspaces();
    setWorkspaces(data.workspaces);
    if (data.workspaces.length > 0) {
      const targetId =
        preferredWsId && data.workspaces.some((w) => w.id === preferredWsId)
          ? preferredWsId
          : data.workspaces[0].id;
      await selectWorkspace(targetId);
    } else {
      setActiveWsId(null);
    }
  }

  async function selectWorkspace(wsId: number) {
    setActiveWsId(wsId);
    setCommentsTarget(null);
    setGlobalError(null);
    try {
      const [wsRes, pagesRes] = await Promise.all([
        api.getWorkspace(wsId),
        api.listPages(wsId, { trashed: false }),
      ]);
      setActiveRole(wsRes.data.role);
      setMembers(wsRes.data.members);
      setPages(pagesRes.data.pages);
      if (pagesRes.data.pages.length > 0) {
        setActiveView({ kind: "page", pageId: pagesRes.data.pages[0].id });
      } else {
        setActiveView({ kind: "tasks" });
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        handleLogoutLocal();
      } else {
        setGlobalError(err instanceof ApiError ? err.message : "Failed to load workspace");
      }
    }
  }

  async function refreshActiveWorkspace() {
    if (!activeWsId) return;
    const [wsRes, pagesRes] = await Promise.all([
      api.getWorkspace(activeWsId),
      api.listPages(activeWsId, { trashed: false }),
    ]);
    setActiveRole(wsRes.data.role);
    setMembers(wsRes.data.members);
    setPages(pagesRes.data.pages);
  }

  function handleLogoutLocal() {
    setStoredToken(null);
    setUser(null);
    setWorkspaces([]);
    setActiveWsId(null);
    setPages([]);
    setCommentsTarget(null);
  }

  async function handleLogout() {
    try {
      await api.logout();
    } catch {
      // Ignore logout network errors; clear local session
    }
    handleLogoutLocal();
  }

  async function handleCreateWorkspace(e: FormEvent) {
    e.preventDefault();
    if (!newWsName.trim()) return;
    try {
      const { data } = await api.createWorkspace(newWsName.trim());
      setNewWsName("");
      setCreatingWs(false);
      await loadWorkspaces(data.workspace.id);
    } catch (err) {
      setGlobalError(err instanceof ApiError ? err.message : "Could not create workspace");
    }
  }

  async function handleCreatePage(parentId: number | null = null) {
    if (!activeWsId || !CAN_EDIT.has(activeRole)) return;
    try {
      const { data } = await api.createPage(activeWsId, {
        title: "Untitled",
        parent_id: parentId,
        icon: "📄",
      });
      if (parentId) {
        setExpandedPages((prev) => ({ ...prev, [parentId]: true }));
      }
      setPages((prev) => [data.page, ...prev]);
      setActiveView({ kind: "page", pageId: data.page.id });
    } catch (err) {
      setGlobalError(err instanceof ApiError ? err.message : "Could not create page");
    }
  }

  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === activeWsId) || null,
    [workspaces, activeWsId],
  );

  const favoritePages = useMemo(() => pages.filter((p) => p.is_favorite), [pages]);

  function renderPageTree(parentId: number | null = null, depth = 0) {
    const nodes = pages.filter((p) => p.parent_id === parentId);
    if (nodes.length === 0) return null;

    return nodes.map((p) => {
      const hasChildren = pages.some((c) => c.parent_id === p.id);
      const isExpanded = Boolean(expandedPages[p.id]);
      const isActive = activeView.kind === "page" && activeView.pageId === p.id;
      return (
        <div key={p.id}>
          <div
            className={`nav-item ${isActive ? "active" : ""}`}
            style={{ paddingLeft: 8 + depth * 14 }}
          >
            <button
              type="button"
              className="nav-item-label"
              style={{ flex: 1, padding: 0, textAlign: "left" }}
              onClick={() => setActiveView({ kind: "page", pageId: p.id })}
            >
              {hasChildren ? (
                <span
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedPages((prev) => ({ ...prev, [p.id]: !isExpanded }));
                  }}
                >
                  {isExpanded ? "▾" : "▸"}
                </span>
              ) : (
                <span style={{ opacity: 0.35 }}>•</span>
              )}
              <span>{p.icon || "📄"}</span>
              <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{p.title}</span>
            </button>
            {CAN_EDIT.has(activeRole) && (
              <span className="tree-actions">
                <button
                  type="button"
                  title="Add sub-page"
                  style={{ padding: "1px 5px" }}
                  onClick={() => void handleCreatePage(p.id)}
                >
                  +
                </button>
              </span>
            )}
          </div>
          {hasChildren && isExpanded && renderPageTree(p.id, depth + 1)}
        </div>
      );
    });
  }

  if (booting) {
    return (
      <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>
        Loading Workspace Core...
      </div>
    );
  }

  if (!user) {
    return (
      <AuthScreen
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
        onAuthenticated={(token, authedUser, defaultWs) => {
          setStoredToken(token);
          setUser(authedUser);
          void loadWorkspaces(defaultWs?.id);
        }}
      />
    );
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${sidebarOpen ? "" : "collapsed"}`} aria-label="Workspace sidebar">
        <div className="ws-switcher">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <select
              className="select"
              aria-label="Switch workspace"
              value={activeWsId ?? ""}
              onChange={(e) => void selectWorkspace(Number(e.target.value))}
            >
              {workspaces.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} ({w.role})
                </option>
              ))}
            </select>
            <button
              type="button"
              title="New workspace"
              onClick={() => setCreatingWs((v) => !v)}
            >
              +
            </button>
          </div>
          {creatingWs && (
            <form onSubmit={handleCreateWorkspace} style={{ display: "flex", gap: 4 }}>
              <input
                className="input"
                placeholder="Workspace name..."
                value={newWsName}
                onChange={(e) => setNewWsName(e.target.value)}
                required
              />
              <button type="submit" className="btn-primary">
                Add
              </button>
            </form>
          )}
        </div>

        <button
          type="button"
          className={`nav-item ${activeView.kind === "tasks" ? "active" : ""}`}
          onClick={() => setActiveView({ kind: "tasks" })}
        >
          <span className="nav-item-label">☑ Tasks Hub</span>
        </button>

        <button
          type="button"
          className={`nav-item ${activeView.kind === "members" ? "active" : ""}`}
          onClick={() => setActiveView({ kind: "members" })}
        >
          <span className="nav-item-label">⚙ Members & Settings</span>
        </button>

        {favoritePages.length > 0 && (
          <>
            <div className="nav-section-title">Favorites</div>
            {favoritePages.map((p) => (
              <button
                key={`fav-${p.id}`}
                type="button"
                className={`nav-item ${
                  activeView.kind === "page" && activeView.pageId === p.id ? "active" : ""
                }`}
                onClick={() => setActiveView({ kind: "page", pageId: p.id })}
              >
                <span className="nav-item-label">
                  <span>{p.icon || "📄"}</span>
                  <span>{p.title}</span>
                </span>
              </button>
            ))}
          </>
        )}

        <div className="nav-section-title">
          <span>Pages</span>
          {CAN_EDIT.has(activeRole) && (
            <button
              type="button"
              title="New root page"
              style={{ padding: "1px 6px" }}
              onClick={() => void handleCreatePage(null)}
            >
              +
            </button>
          )}
        </div>
        <div style={{ flex: 1, overflowY: "auto" }}>
          {pages.length === 0 ? (
            <p style={{ fontSize: 12, color: "var(--text-muted)", padding: "4px 8px" }}>
              No pages yet
            </p>
          ) : (
            renderPageTree(null, 0)
          )}
        </div>

        <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8, marginTop: 8 }}>
          <button
            type="button"
            className={`nav-item ${activeView.kind === "trash" ? "active" : ""}`}
            onClick={() => setActiveView({ kind: "trash" })}
          >
            <span className="nav-item-label">🗑 Trash</span>
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              aria-label="Toggle sidebar"
            >
              ☰
            </button>
            <div className="breadcrumb">
              <span>{activeWorkspace?.name || "Workspace"}</span>
              <span>/</span>
              <strong>
                {activeView.kind === "tasks"
                  ? "Tasks Hub"
                  : activeView.kind === "members"
                    ? "Members & Settings"
                    : activeView.kind === "trash"
                      ? "Trash"
                      : pages.find((p) => p.id === activeView.pageId)?.title || "Page"}
              </strong>
            </div>
          </div>

          <div className="topbar-right">
            <span className="badge">@{user.username}</span>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
            >
              {theme === "light" ? "Dark" : "Light"}
            </button>
            <button type="button" className="btn-secondary" onClick={() => void handleLogout()}>
              Logout
            </button>
          </div>
        </header>

        <div className="content-row">
          <main className="canvas">
            {globalError && (
              <div className="alert alert-error" role="alert">
                <span>{globalError}</span>
                <button type="button" onClick={() => setGlobalError(null)}>
                  ✕
                </button>
              </div>
            )}

            {!activeWorkspace ? (
              <div className="empty-state">
                <p>No workspace selected. Create one from the sidebar.</p>
              </div>
            ) : activeView.kind === "page" ? (
              <PageEditor
                workspaceId={activeWorkspace.id}
                pageId={activeView.pageId}
                role={activeRole}
                onPageUpdated={(updated) =>
                  setPages((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))
                }
                onPageTrashed={() => {
                  setCommentsTarget(null);
                  void refreshActiveWorkspace().then(() => setActiveView({ kind: "tasks" }));
                }}
                onSelectPage={(id) => setActiveView({ kind: "page", pageId: id })}
                onCreateChildPage={(parentId) => void handleCreatePage(parentId)}
                onOpenComments={(p) =>
                  setCommentsTarget({ type: "page", id: p.id, title: p.title })
                }
                onCreateTaskForPage={(pageId) =>
                  setActiveView({ kind: "tasks", initialPageId: pageId })
                }
              />
            ) : activeView.kind === "tasks" ? (
              <TasksHub
                workspaceId={activeWorkspace.id}
                role={activeRole}
                members={members}
                pages={pages}
                initialPageId={activeView.initialPageId}
                onOpenComments={(t: TaskItem) =>
                  setCommentsTarget({ type: "task", id: t.id, title: t.title })
                }
              />
            ) : activeView.kind === "members" ? (
              <MembersSettings
                workspace={activeWorkspace}
                currentUserId={user.id}
                currentRole={activeRole}
                members={members}
                onRefresh={refreshActiveWorkspace}
                onLeftWorkspace={() => loadWorkspaces()}
              />
            ) : (
              <TrashView
                workspaceId={activeWorkspace.id}
                role={activeRole}
                onRestored={refreshActiveWorkspace}
              />
            )}
          </main>

          {commentsTarget && activeWorkspace && (
            <CommentsDrawer
              workspaceId={activeWorkspace.id}
              targetType={commentsTarget.type}
              targetId={commentsTarget.id}
              targetTitle={commentsTarget.title}
              userId={user.id}
              role={activeRole}
              onClose={() => setCommentsTarget(null)}
            />
          )}
        </div>
      </div>
    </div>
  );
}
