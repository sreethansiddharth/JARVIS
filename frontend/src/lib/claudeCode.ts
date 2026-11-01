// Claude Code projects API client (v1.8): JARVIS opens the folder in VS Code and Claude Code builds it.
import { ApiError, errorText, getToken } from "./api";

export interface ClaudeOption {
  label: string;
  description?: string;
}
export interface ClaudeQuestionItem {
  question: string;
  header?: string;
  multiSelect?: boolean;
  options: ClaudeOption[];
}
export interface ClaudeQuestion {
  id: string;
  session_id: string;
  created_at: string;
  questions: ClaudeQuestionItem[];
  answers: Record<string, string> | null;
  status: "pending" | "answered" | "cancelled";
  answered_at: string | null;
  project?: string;
}
export interface ClaudeLogEntry {
  ts: string;
  kind: "claude" | "tool" | "jarvis" | "you" | "question";
  text: string;
}
export interface ClaudeProject {
  id: string;
  created_at: string;
  source: "chat" | "dashboard";
  name: string;
  idea: string;
  folder: string;
  status: "awaiting_start" | "running" | "waiting" | "done" | "failed" | "cancelled" | "interrupted";
  auto_edits: boolean;
  mode?: "vscode" | "background";
  start_action_id: string | null;
  claude_session_id: string | null;
  result: string | null;
  error: string | null;
  turns: number;
  log: ClaudeLogEntry[];
  questions: ClaudeQuestion[];
  started_at: string | null;
  finished_at: string | null;
}
export interface ClaudeInfo {
  available: boolean;
  max_live: number;
  workspace: string;
}

async function req<T>(path: string, method: "GET" | "POST", body?: unknown): Promise<T> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(`/api/claude${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError("Cannot reach the JARVIS server.", 0);
  }
  if (res.status === 401) {
    window.dispatchEvent(new Event("jarvis:unauthorized"));
    throw new ApiError("Invalid or missing token.", 401);
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON body */
  }
  if (!res.ok) throw new ApiError(errorText((data as { detail?: unknown } | null)?.detail, res.status), res.status);
  return data as T;
}

export const claude = {
  projects: () => req<{ projects: ClaudeProject[]; info: ClaudeInfo }>("/projects", "GET"),
  create: (name: string, idea: string, auto_edits: boolean, mode: "vscode" | "background" = "vscode") =>
    req<{ project: ClaudeProject }>("/projects", "POST", { name, idea, auto_edits, mode }),
  start: (id: string) => req<{ project: ClaudeProject }>(`/projects/${id}/start`, "POST"),
  cancel: (id: string) => req<{ project: ClaudeProject }>(`/projects/${id}/cancel`, "POST"),
  message: (id: string, text: string) => req<{ project: ClaudeProject }>(`/projects/${id}/message`, "POST", { text }),
  questions: () => req<{ questions: ClaudeQuestion[] }>("/questions", "GET"),
  answer: (id: string, answers: Record<string, string>) => req<{ question: ClaudeQuestion }>(`/questions/${id}/answer`, "POST", { answers }),
};
