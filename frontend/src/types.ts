export type WorkspaceRole = "owner" | "admin" | "editor" | "commenter" | "viewer";

export type BlockType =
  | "paragraph"
  | "heading_1"
  | "heading_2"
  | "heading_3"
  | "bulleted_list"
  | "numbered_list"
  | "to_do"
  | "code"
  | "quote"
  | "callout"
  | "divider";

export interface ContentBlock {
  id: string;
  type: BlockType;
  content: string;
  checked?: boolean;
  language?: string;
  icon?: string;
}

export interface User {
  id: number;
  username: string;
  email: string;
  created_at: string;
}

export interface Workspace {
  id: number;
  name: string;
  slug: string;
  owner_id: number;
  role: WorkspaceRole;
  created_at: string;
}

export interface WorkspaceMember {
  user_id: number;
  username: string;
  email: string;
  role: WorkspaceRole;
  created_at: string;
}

export interface PageItem {
  id: number;
  workspace_id: number;
  parent_id: number | null;
  title: string;
  icon: string;
  blocks?: ContentBlock[];
  is_favorite: boolean;
  is_trashed: boolean;
  deleted_at: string | null;
  retention_days: number;
  expires_at: string | null;
  created_by: number;
  updated_by: number;
  created_at: string;
  updated_at: string;
}

export type TaskStatus = "todo" | "in_progress" | "done";
export type TaskPriority = "low" | "medium" | "high";

export interface TaskItem {
  id: number;
  workspace_id: number;
  page_id: number | null;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  assignee_id: number | null;
  created_by: number | null;
  due_date: string | null;
  tags: string[];
  position: number;
  is_trashed: boolean;
  deleted_at: string | null;
  retention_days: number;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskStats {
  total: number;
  by_status: Record<TaskStatus, number>;
  by_priority: Record<TaskPriority, number>;
  overdue: number;
}

export interface CommentItem {
  id: number;
  workspace_id: number;
  target_type: "page" | "task";
  target_id: number;
  parent_comment_id: number | null;
  author_id: number;
  author_username?: string;
  body: string;
  is_resolved: boolean;
  created_at: string;
  updated_at: string;
}

export interface ApiErrorPayload {
  code: string;
  message: string;
  request_id?: string;
  details?: Record<string, unknown>;
}
