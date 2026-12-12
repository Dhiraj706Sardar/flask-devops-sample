import type {
  ApiErrorPayload,
  CommentItem,
  ContentBlock,
  PageItem,
  TaskItem,
  TaskPriority,
  TaskStats,
  TaskStatus,
  User,
  Workspace,
  WorkspaceMember,
  WorkspaceRole,
} from "./types";

export class ApiError extends Error {
  status: number;
  code: string;
  requestId: string;
  retryAfter?: number;
  details?: Record<string, unknown>;

  constructor(
    status: number,
    payload: ApiErrorPayload,
    requestId: string,
    retryAfter?: number,
  ) {
    super(payload.message || "Request failed");
    this.status = status;
    this.code = payload.code || "error";
    this.requestId = payload.request_id || requestId;
    this.retryAfter = retryAfter;
    this.details = payload.details;
  }
}

const TOKEN_STORAGE_KEY = "workspace_core_token";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  tokenOverride?: string | null,
): Promise<{ data: T; requestId: string }> {
  const token = tokenOverride !== undefined ? tokenOverride : getStoredToken();
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(path, { ...options, headers });
  const requestId = res.headers.get("X-Request-ID") || "";
  const retryHeader = res.headers.get("Retry-After");
  const retryAfter = retryHeader ? Number(retryHeader) : undefined;

  let json: Record<string, unknown> = {};
  try {
    json = (await res.json()) as Record<string, unknown>;
  } catch {
    json = {};
  }

  if (!res.ok) {
    const errObj = (json.error as ApiErrorPayload | undefined) || {
      code: "http_error",
      message: `HTTP ${res.status}`,
      request_id: requestId,
    };
    throw new ApiError(res.status, errObj, requestId, retryAfter);
  }

  return { data: json as T, requestId };
}

export const api = {
  health: () => request<{ status: string }>("/health", {}, null),

  register: (username: string, email: string, password: string) =>
    request<{
      access_token: string;
      user: User;
      default_workspace: Workspace;
    }>(
      "/api/auth/register",
      {
        method: "POST",
        body: JSON.stringify({ username, email, password }),
      },
      null,
    ),

  login: (identifier: string, password: string) =>
    request<{ access_token: string; user: User }>(
      "/api/auth/login",
      {
        method: "POST",
        body: JSON.stringify({ username: identifier, password }),
      },
      null,
    ),

  me: () => request<{ user: User }>("/api/auth/me"),

  logout: () => request<{ message: string }>("/api/auth/logout", { method: "POST" }),

  listWorkspaces: () =>
    request<{ workspaces: Workspace[]; total: number }>("/api/workspaces?limit=100&offset=0"),

  createWorkspace: (name: string) =>
    request<{ workspace: Workspace }>("/api/workspaces", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),

  getWorkspace: (wsId: number) =>
    request<{ workspace: Workspace; role: WorkspaceRole; members: WorkspaceMember[] }>(
      `/api/workspaces/${wsId}`,
    ),

  inviteMember: (wsId: number, identifier: string, role: WorkspaceRole) =>
    request<{ member: WorkspaceMember }>(`/api/workspaces/${wsId}/members`, {
      method: "POST",
      body: JSON.stringify(
        identifier.includes("@") ? { email: identifier, role } : { username: identifier, role },
      ),
    }),

  updateMemberRole: (wsId: number, userId: number, role: WorkspaceRole) =>
    request<{ member: WorkspaceMember }>(`/api/workspaces/${wsId}/members/${userId}`, {
      method: "PATCH",
      body: JSON.stringify({ role }),
    }),

  removeMember: (wsId: number, userId: number) =>
    request<{ removed: boolean }>(`/api/workspaces/${wsId}/members/${userId}`, {
      method: "DELETE",
    }),

  listPages: (wsId: number, params: { trashed?: boolean; favorite?: boolean } = {}) => {
    const q = new URLSearchParams({ limit: "100", offset: "0" });
    if (params.trashed !== undefined) q.set("trashed", String(params.trashed));
    if (params.favorite !== undefined) q.set("favorite", String(params.favorite));
    return request<{ pages: PageItem[]; total: number }>(
      `/api/workspaces/${wsId}/pages?${q.toString()}`,
    );
  },

  getPage: (wsId: number, pageId: number) =>
    request<{ page: PageItem; children: PageItem[] }>(
      `/api/workspaces/${wsId}/pages/${pageId}`,
    ),

  createPage: (
    wsId: number,
    payload: { title: string; parent_id?: number | null; icon?: string; blocks?: ContentBlock[] },
  ) =>
    request<{ page: PageItem }>(`/api/workspaces/${wsId}/pages`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updatePage: (
    wsId: number,
    pageId: number,
    payload: {
      title?: string;
      icon?: string;
      parent_id?: number | null;
      blocks?: ContentBlock[];
      is_favorite?: boolean;
      expected_updated_at?: string;
    },
  ) =>
    request<{ page: PageItem }>(`/api/workspaces/${wsId}/pages/${pageId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deletePage: (wsId: number, pageId: number, permanent = false) =>
    request<{ trashed?: boolean; deleted?: boolean }>(
      `/api/workspaces/${wsId}/pages/${pageId}${permanent ? "?permanent=true" : ""}`,
      { method: "DELETE" },
    ),

  restorePage: (wsId: number, pageId: number) =>
    request<{ page: PageItem }>(`/api/workspaces/${wsId}/pages/${pageId}/restore`, {
      method: "POST",
    }),

  listTasks: (
    wsId: number,
    params: {
      status?: string;
      priority?: string;
      assignee_id?: string;
      page_id?: string;
      trashed?: boolean;
    } = {},
  ) => {
    const q = new URLSearchParams({ limit: "100", offset: "0" });
    if (params.status) q.set("status", params.status);
    if (params.priority) q.set("priority", params.priority);
    if (params.assignee_id) q.set("assignee_id", params.assignee_id);
    if (params.page_id) q.set("page_id", params.page_id);
    if (params.trashed !== undefined) q.set("trashed", String(params.trashed));
    return request<{ tasks: TaskItem[]; total: number; cached: boolean }>(
      `/api/workspaces/${wsId}/tasks?${q.toString()}`,
    );
  },

  taskStats: (wsId: number) =>
    request<TaskStats>(`/api/workspaces/${wsId}/tasks/stats`),

  createTask: (
    wsId: number,
    payload: {
      title: string;
      description?: string;
      status?: TaskStatus;
      priority?: TaskPriority;
      page_id?: number | null;
      assignee_id?: number | null;
      due_date?: string | null;
      tags?: string[];
      position?: number;
    },
  ) =>
    request<{ task: TaskItem }>(`/api/workspaces/${wsId}/tasks`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateTask: (
    wsId: number,
    taskId: number,
    payload: Partial<{
      title: string;
      description: string;
      status: TaskStatus;
      priority: TaskPriority;
      page_id: number | null;
      assignee_id: number | null;
      due_date: string | null;
      tags: string[];
      position: number;
    }>,
  ) =>
    request<{ task: TaskItem }>(`/api/workspaces/${wsId}/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteTask: (wsId: number, taskId: number, permanent = false) =>
    request<{ trashed?: boolean; deleted?: boolean }>(
      `/api/workspaces/${wsId}/tasks/${taskId}${permanent ? "?permanent=true" : ""}`,
      { method: "DELETE" },
    ),

  restoreTask: (wsId: number, taskId: number) =>
    request<{ task: TaskItem }>(`/api/workspaces/${wsId}/tasks/${taskId}/restore`, {
      method: "POST",
    }),

  listComments: (wsId: number, targetType: "page" | "task", targetId: number) =>
    request<{ comments: CommentItem[] }>(
      `/api/workspaces/${wsId}/comments?target_type=${targetType}&target_id=${targetId}`,
    ),

  createComment: (
    wsId: number,
    payload: {
      target_type: "page" | "task";
      target_id: number;
      body: string;
      parent_comment_id?: number | null;
    },
  ) =>
    request<{ comment: CommentItem }>(`/api/workspaces/${wsId}/comments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateComment: (
    wsId: number,
    commentId: number,
    payload: { body?: string; is_resolved?: boolean },
  ) =>
    request<{ comment: CommentItem }>(`/api/workspaces/${wsId}/comments/${commentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteComment: (wsId: number, commentId: number) =>
    request<{ deleted: boolean }>(`/api/workspaces/${wsId}/comments/${commentId}`, {
      method: "DELETE",
    }),
};
