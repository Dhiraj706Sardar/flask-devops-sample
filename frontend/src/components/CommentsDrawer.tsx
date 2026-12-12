import { FormEvent, useEffect, useState } from "react";
import { ApiError, api } from "../api";
import type { CommentItem, WorkspaceRole } from "../types";

interface CommentsDrawerProps {
  workspaceId: number;
  targetType: "page" | "task";
  targetId: number;
  targetTitle: string;
  userId: number;
  role: WorkspaceRole;
  onClose: () => void;
}

const CAN_COMMENT = new Set<WorkspaceRole>(["owner", "admin", "editor", "commenter"]);
const CAN_RESOLVE_ANY = new Set<WorkspaceRole>(["owner", "admin", "editor"]);
const IS_ADMIN = new Set<WorkspaceRole>(["owner", "admin"]);

export function CommentsDrawer({
  workspaceId,
  targetType,
  targetId,
  targetTitle,
  userId,
  role,
  onClose,
}: CommentsDrawerProps) {
  const [comments, setComments] = useState<CommentItem[]>([]);
  const [tab, setTab] = useState<"open" | "resolved">("open");
  const [body, setBody] = useState("");
  const [replyTo, setReplyTo] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const { data } = await api.listComments(workspaceId, targetType, targetId);
      setComments(data.comments);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load comments");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, [workspaceId, targetType, targetId]);

  async function handlePost(e: FormEvent) {
    e.preventDefault();
    if (!body.trim()) return;
    setError(null);
    try {
      const { data } = await api.createComment(workspaceId, {
        target_type: targetType,
        target_id: targetId,
        body: body.trim(),
        parent_comment_id: replyTo,
      });
      setComments((prev) => [...prev, data.comment]);
      setBody("");
      setReplyTo(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not post comment");
    }
  }

  async function toggleResolve(c: CommentItem) {
    try {
      const { data } = await api.updateComment(workspaceId, c.id, {
        is_resolved: !c.is_resolved,
      });
      setComments((prev) => prev.map((x) => (x.id === c.id ? data.comment : x)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update comment");
    }
  }

  async function handleDelete(c: CommentItem) {
    try {
      await api.deleteComment(workspaceId, c.id);
      setComments((prev) => prev.filter((x) => x.id !== c.id && x.parent_comment_id !== c.id));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not delete comment");
    }
  }

  const filtered = comments.filter((c) => (tab === "open" ? !c.is_resolved : c.is_resolved));

  return (
    <aside className="drawer" aria-label="Comments">
      <div className="drawer-header">
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          Comments · {targetTitle || "Untitled"}
        </span>
        <button type="button" onClick={onClose} aria-label="Close comments">
          ✕
        </button>
      </div>

      <div style={{ padding: "8px 14px", borderBottom: "1px solid var(--border)" }}>
        <div className="tablist" style={{ marginBottom: 0 }}>
          <button
            type="button"
            aria-selected={tab === "open"}
            onClick={() => setTab("open")}
          >
            Open ({comments.filter((c) => !c.is_resolved).length})
          </button>
          <button
            type="button"
            aria-selected={tab === "resolved"}
            onClick={() => setTab("resolved")}
          >
            Resolved ({comments.filter((c) => c.is_resolved).length})
          </button>
        </div>
      </div>

      <div className="drawer-body">
        {error && (
          <div className="alert alert-error" role="alert">
            <span>{error}</span>
          </div>
        )}

        {loading ? (
          <p style={{ color: "var(--text-muted)" }}>Loading comments...</p>
        ) : filtered.length === 0 ? (
          <div className="empty-state" style={{ padding: 20 }}>
            {tab === "open" ? "No open comments yet." : "No resolved comments."}
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {filtered.map((c) => {
              const canResolve = c.author_id === userId || CAN_RESOLVE_ANY.has(role);
              const canDelete = c.author_id === userId || IS_ADMIN.has(role);
              return (
                <div
                  key={c.id}
                  style={{
                    background: "var(--bg-elevated)",
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    padding: 10,
                    marginLeft: c.parent_comment_id ? 14 : 0,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      fontSize: 11.5,
                      color: "var(--text-muted)",
                      marginBottom: 4,
                    }}
                  >
                    <strong>@{c.author_username || `user-${c.author_id}`}</strong>
                    <span>{new Date(c.created_at).toLocaleDateString()}</span>
                  </div>
                  <p style={{ margin: "0 0 8px", whiteSpace: "pre-wrap" }}>{c.body}</p>
                  <div style={{ display: "flex", gap: 6, fontSize: 12 }}>
                    {!c.parent_comment_id && CAN_COMMENT.has(role) && (
                      <button type="button" onClick={() => setReplyTo(c.id)}>
                        Reply
                      </button>
                    )}
                    {canResolve && (
                      <button type="button" onClick={() => void toggleResolve(c)}>
                        {c.is_resolved ? "Reopen" : "Resolve"}
                      </button>
                    )}
                    {canDelete && (
                      <button
                        type="button"
                        style={{ color: "var(--danger)" }}
                        onClick={() => void handleDelete(c)}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {CAN_COMMENT.has(role) && (
        <form
          onSubmit={handlePost}
          style={{ padding: 12, borderTop: "1px solid var(--border)", background: "var(--bg-elevated)" }}
        >
          {replyTo !== null && (
            <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginBottom: 4 }}>
              Replying to comment #{replyTo}{" "}
              <button type="button" onClick={() => setReplyTo(null)}>
                Cancel
              </button>
            </div>
          )}
          <textarea
            className="textarea"
            rows={2}
            placeholder="Write a comment..."
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
          <button
            type="submit"
            className="btn-primary"
            style={{ width: "100%", marginTop: 8 }}
            disabled={!body.trim()}
          >
            Post Comment
          </button>
        </form>
      )}
    </aside>
  );
}
