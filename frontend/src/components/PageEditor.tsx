import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api";
import type { BlockType, ContentBlock, PageItem, TaskItem, WorkspaceRole } from "../types";

interface PageEditorProps {
  workspaceId: number;
  pageId: number;
  role: WorkspaceRole;
  onPageUpdated: (page: PageItem) => void;
  onPageTrashed: (pageId: number) => void;
  onSelectPage: (pageId: number) => void;
  onCreateChildPage: (parentId: number) => void;
  onOpenComments: (page: PageItem) => void;
  onCreateTaskForPage: (pageId: number) => void;
}

const BLOCK_TYPES: { value: BlockType; label: string }[] = [
  { value: "paragraph", label: "Text" },
  { value: "heading_1", label: "Heading 1" },
  { value: "heading_2", label: "Heading 2" },
  { value: "heading_3", label: "Heading 3" },
  { value: "to_do", label: "To-do" },
  { value: "bulleted_list", label: "Bullet" },
  { value: "numbered_list", label: "Numbered" },
  { value: "callout", label: "Callout" },
  { value: "quote", label: "Quote" },
  { value: "code", label: "Code" },
  { value: "divider", label: "Divider" },
];

const CAN_EDIT = new Set<WorkspaceRole>(["owner", "admin", "editor"]);

export function PageEditor({
  workspaceId,
  pageId,
  role,
  onPageUpdated,
  onPageTrashed,
  onSelectPage,
  onCreateChildPage,
  onOpenComments,
  onCreateTaskForPage,
}: PageEditorProps) {
  const [page, setPage] = useState<PageItem | null>(null);
  const [children, setChildren] = useState<PageItem[]>([]);
  const [linkedTasks, setLinkedTasks] = useState<TaskItem[]>([]);
  const [title, setTitle] = useState("");
  const [icon, setIcon] = useState("");
  const [blocks, setBlocks] = useState<ContentBlock[]>([]);
  const [loading, setLoading] = useState(true);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "conflict">("idle");
  const [error, setError] = useState<string | null>(null);
  const saveTimer = useRef<number | null>(null);
  const expectedUpdatedAt = useRef<string | undefined>(undefined);

  const canEdit = CAN_EDIT.has(role);

  async function load() {
    setLoading(true);
    setError(null);
    setSaveState("idle");
    try {
      const [{ data }, tasksRes] = await Promise.all([
        api.getPage(workspaceId, pageId),
        api.listTasks(workspaceId, { page_id: String(pageId), trashed: false }),
      ]);
      setPage(data.page);
      setChildren(data.children);
      setLinkedTasks(tasksRes.data.tasks);
      setTitle(data.page.title);
      setIcon(data.page.icon || "📄");
      setBlocks(data.page.blocks || []);
      expectedUpdatedAt.current = data.page.updated_at;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load page");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    return () => {
      if (saveTimer.current) window.clearTimeout(saveTimer.current);
    };
  }, [workspaceId, pageId]);

  function scheduleSave(nextTitle: string, nextIcon: string, nextBlocks: ContentBlock[]) {
    if (!canEdit) return;
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    setSaveState("saving");
    saveTimer.current = window.setTimeout(() => {
      void persistSave(nextTitle, nextIcon, nextBlocks, false);
    }, 650);
  }

  async function persistSave(
    nextTitle: string,
    nextIcon: string,
    nextBlocks: ContentBlock[],
    forceOverwrite: boolean,
  ) {
    try {
      const { data } = await api.updatePage(workspaceId, pageId, {
        title: nextTitle.trim() || "Untitled",
        icon: nextIcon,
        blocks: nextBlocks,
        expected_updated_at: forceOverwrite ? undefined : expectedUpdatedAt.current,
      });
      expectedUpdatedAt.current = data.page.updated_at;
      setPage(data.page);
      setSaveState("saved");
      onPageUpdated(data.page);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setSaveState("conflict");
      } else {
        setError(err instanceof ApiError ? err.message : "Save failed");
        setSaveState("idle");
      }
    }
  }

  async function toggleFavorite() {
    if (!page || !canEdit) return;
    try {
      const { data } = await api.updatePage(workspaceId, page.id, {
        is_favorite: !page.is_favorite,
      });
      setPage(data.page);
      expectedUpdatedAt.current = data.page.updated_at;
      onPageUpdated(data.page);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update favorite");
    }
  }

  async function moveToTrash() {
    if (!page || !canEdit) return;
    try {
      await api.deletePage(workspaceId, page.id, false);
      onPageTrashed(page.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to move page to Trash");
    }
  }

  function addBlock(type: BlockType = "paragraph") {
    const next: ContentBlock[] = [
      ...blocks,
      {
        id: `b_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        type,
        content: "",
        ...(type === "to_do" ? { checked: false } : {}),
        ...(type === "code" ? { language: "bash" } : {}),
      },
    ];
    setBlocks(next);
    scheduleSave(title, icon, next);
  }

  function updateBlock(index: number, patch: Partial<ContentBlock>) {
    const next = blocks.map((b, i) => (i === index ? { ...b, ...patch } : b));
    setBlocks(next);
    scheduleSave(title, icon, next);
  }

  function removeBlock(index: number) {
    const next = blocks.filter((_, i) => i !== index);
    setBlocks(next);
    scheduleSave(title, icon, next);
  }

  if (loading) {
    return <p style={{ color: "var(--text-muted)" }}>Loading page...</p>;
  }

  if (!page) {
    return (
      <div className="empty-state">
        <p>{error || "Page not found."}</p>
      </div>
    );
  }

  return (
    <div className="page-container">
      {error && (
        <div className="alert alert-error" role="alert">
          <span>{error}</span>
        </div>
      )}

      {saveState === "conflict" && (
        <div className="alert alert-warning" role="alert">
          <span>This page was updated by another member.</span>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn-secondary" onClick={() => void load()}>
              Reload Latest
            </button>
            <button
              type="button"
              className="btn-primary"
              onClick={() => void persistSave(title, icon, blocks, true)}
            >
              Overwrite
            </button>
          </div>
        </div>
      )}

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: 14,
          gap: 8,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "var(--text-muted)" }}>
          {!canEdit && <span className="badge">Read-only ({role})</span>}
          {saveState === "saving" && <span>Saving...</span>}
          {saveState === "saved" && <span>Saved ✓</span>}
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <button
            type="button"
            className="btn-secondary"
            disabled={!canEdit}
            onClick={() => void toggleFavorite()}
          >
            {page.is_favorite ? "★ Favorited" : "☆ Favorite"}
          </button>
          <button type="button" className="btn-secondary" onClick={() => onOpenComments(page)}>
            💬 Comments
          </button>
          {canEdit && (
            <button type="button" className="btn-danger" onClick={() => void moveToTrash()}>
              Move to Trash
            </button>
          )}
        </div>
      </div>

      <div className="page-title-row">
        <input
          className="page-icon-input"
          aria-label="Page icon"
          value={icon}
          disabled={!canEdit}
          maxLength={8}
          onChange={(e) => {
            setIcon(e.target.value);
            scheduleSave(title, e.target.value, blocks);
          }}
        />
        <input
          className="page-title-input"
          aria-label="Page title"
          value={title}
          disabled={!canEdit}
          placeholder="Untitled"
          onChange={(e) => {
            setTitle(e.target.value);
            scheduleSave(e.target.value, icon, blocks);
          }}
        />
      </div>

      <div className="block-list">
        {blocks.length === 0 && (
          <p style={{ color: "var(--text-muted)", fontStyle: "italic" }}>
            {canEdit ? "No blocks yet. Add a block below to start writing." : "This page has no content."}
          </p>
        )}

        {blocks.map((block, idx) => (
          <div key={block.id} className="block-row">
            {canEdit && (
              <select
                className="select block-type-select"
                aria-label="Block type"
                value={block.type}
                onChange={(e) => updateBlock(idx, { type: e.target.value as BlockType })}
              >
                {BLOCK_TYPES.map((bt) => (
                  <option key={bt.value} value={bt.value}>
                    {bt.label}
                  </option>
                ))}
              </select>
            )}

            {block.type === "to_do" && (
              <input
                type="checkbox"
                checked={Boolean(block.checked)}
                disabled={!canEdit}
                style={{ marginTop: 7 }}
                onChange={(e) => updateBlock(idx, { checked: e.target.checked })}
              />
            )}

            {block.type === "bulleted_list" && <span style={{ marginTop: 4 }}>•</span>}
            {block.type === "numbered_list" && <span style={{ marginTop: 4 }}>{idx + 1}.</span>}

            {block.type === "divider" ? (
              <hr style={{ flex: 1, border: "none", borderTop: "1px solid var(--border)", margin: "12px 0" }} />
            ) : (
              <textarea
                rows={block.type === "code" ? 3 : 1}
                disabled={!canEdit}
                value={block.content}
                placeholder={`Write ${block.type.replace("_", " ")}...`}
                className={`block-input ${
                  block.type === "heading_1"
                    ? "block-h1"
                    : block.type === "heading_2"
                      ? "block-h2"
                      : block.type === "heading_3"
                        ? "block-h3"
                        : block.type === "code"
                          ? "block-code"
                          : block.type === "quote"
                            ? "block-quote"
                            : block.type === "callout"
                              ? "block-callout"
                              : ""
                }`}
                style={
                  block.type === "to_do" && block.checked
                    ? { textDecoration: "line-through", color: "var(--text-muted)" }
                    : undefined
                }
                onChange={(e) => updateBlock(idx, { content: e.target.value })}
              />
            )}

            {canEdit && (
              <button
                type="button"
                aria-label="Delete block"
                onClick={() => removeBlock(idx)}
                style={{ color: "var(--text-muted)" }}
              >
                ✕
              </button>
            )}
          </div>
        ))}
      </div>

      {canEdit && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 30 }}>
          <button type="button" className="btn-secondary" onClick={() => addBlock("paragraph")}>
            + Text
          </button>
          <button type="button" className="btn-secondary" onClick={() => addBlock("heading_1")}>
            + H1
          </button>
          <button type="button" className="btn-secondary" onClick={() => addBlock("to_do")}>
            + To-do
          </button>
          <button type="button" className="btn-secondary" onClick={() => addBlock("callout")}>
            + Callout
          </button>
          <button type="button" className="btn-secondary" onClick={() => addBlock("code")}>
            + Code
          </button>
          <button type="button" className="btn-secondary" onClick={() => addBlock("divider")}>
            + Divider
          </button>
        </div>
      )}

      {/* Child Sub-pages */}
      <section style={{ borderTop: "1px solid var(--border)", paddingTop: 18, marginBottom: 24 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <h3 style={{ margin: 0, fontSize: 14 }}>Sub-pages ({children.length})</h3>
          {canEdit && (
            <button type="button" className="btn-secondary" onClick={() => onCreateChildPage(page.id)}>
              + Add Sub-page
            </button>
          )}
        </div>
        {children.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {children.map((c) => (
              <button
                key={c.id}
                type="button"
                className="btn-secondary"
                onClick={() => onSelectPage(c.id)}
              >
                {c.icon || "📄"} {c.title}
              </button>
            ))}
          </div>
        )}
      </section>

      {/* Linked Tasks */}
      <section style={{ borderTop: "1px solid var(--border)", paddingTop: 18 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <h3 style={{ margin: 0, fontSize: 14 }}>Linked Tasks ({linkedTasks.length})</h3>
          {canEdit && (
            <button type="button" className="btn-secondary" onClick={() => onCreateTaskForPage(page.id)}>
              + Add Task
            </button>
          )}
        </div>
        {linkedTasks.length === 0 ? (
          <p style={{ color: "var(--text-muted)", fontSize: 13 }}>No tasks linked to this page.</p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {linkedTasks.map((t) => (
              <div
                key={t.id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  padding: "8px 10px",
                  border: "1px solid var(--border)",
                  borderRadius: 8,
                }}
              >
                <span>{t.title}</span>
                <div style={{ display: "flex", gap: 6 }}>
                  <span className="badge">{t.status}</span>
                  <span className={`badge badge-${t.priority}`}>{t.priority}</span>
                  {t.due_date && <span className="badge">{t.due_date}</span>}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
