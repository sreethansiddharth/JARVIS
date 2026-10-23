// Task Crew API client (v1.7): several personal tasks at once, one agent each.
import { ApiError, errorText, getToken } from "./api";

export interface CrewStep {
  tool: string;
  args: Record<string, unknown>;
  ok: boolean;
  decision: string | null;
  error: string | null;
  auto_approved: boolean;
  ts: string;
}
export interface CrewTask {
  id: string;
  batch_id: string;
  position: number;
  title: string;
  status: "queued" | "running" | "waiting" | "done" | "failed" | "cancelled" | "interrupted";
  result: string | null;
  error: string | null;
  model_calls: number;
  tool_calls: number;
  trace: CrewStep[];
  started_at: string | null;
  finished_at: string | null;
}
export interface CrewList {
  id: string;
  created_at: string;
  source: "chat" | "dashboard";
  status: "awaiting_start" | "running" | "done" | "cancelled";
  auto_safe: boolean;
  start_action_id: string | null;
  summary: string | null;
  finished_at: string | null;
  tasks: CrewTask[];
}
export interface CrewSettings {
  autostart: boolean;
  auto_safe: boolean;
  max_tasks: number;
  llm_configured: boolean;
}

async function req<T>(path: string, method: "GET" | "POST", body?: unknown): Promise<T> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(`/api/crew${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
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

export const crew = {
  lists: () => req<{ lists: CrewList[]; settings: CrewSettings }>("/lists", "GET"),
  create: (tasks: string[], auto_safe: boolean) => req<{ list: CrewList }>("/lists", "POST", { tasks, auto_safe, start: true }),
  start: (id: string) => req<{ list: CrewList }>(`/lists/${id}/start`, "POST"),
  cancel: (id: string) => req<{ list: CrewList }>(`/lists/${id}/cancel`, "POST"),
  cancelTask: (id: string) => req<{ list: CrewList }>(`/tasks/${id}/cancel`, "POST"),
  retryTask: (id: string) => req<{ list: CrewList }>(`/tasks/${id}/retry`, "POST"),
  setSettings: (s: { autostart?: boolean; auto_safe?: boolean }) => req<{ settings: CrewSettings }>("/settings", "POST", s),
};

/** "- a\n2) b\n\n c" -> ["a", "b", "c"]: one task per non-empty line, list markers removed. */
export function parseTasks(text: string): string[] {
  return text
    .split("\n")
    .map((l) => l.replace(/^\s*(?:[-*•]|\d{1,2}[.)]|\[\s?\])\s+/, "").trim())
    .filter(Boolean);
}
