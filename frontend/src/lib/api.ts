// API client. The token lives in localStorage and is sent as a bearer token.

const TOKEN_KEY = "jarvis_token";

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}
export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token.trim());
}
export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: nothing to clear */
  }
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export interface Approval {
  id: string;
  created_at: string;
  expires_at: string;
  tool: string;
  risk: "write" | "dangerous";
  arguments: Record<string, unknown>;
  summary: string;
  paths: string[];
  preview: string | null;
  tier: 1 | 2 | 3;
  mode: "batch" | "safe";
  project: string | null;
  status: "pending" | "approved" | "rejected" | "executed" | "failed" | "expired";
  result: { ok?: boolean; error?: string } | null;
  requires_confirmation: boolean;
  confirm_target: string | null;
  project_id?: string | null;
  agent_id?: string | null;
  agent_label?: string | null;
  auto_approved?: boolean;
}
export interface PlanVersion {
  id?: string;
  name: string;
  folder: string;
  scope: string;
  deliverables: string[];
  depends_on: string[];
  checks: string[];
  acceptance: string[];
  render?: { entry: string } | null;
}
export interface Plan {
  name: string;
  summary?: string;
  versions: PlanVersion[];
  integration_checks: string[];
}
export interface CheckResult {
  command: string;
  ok: boolean;
  exit_code: number | null;
  output?: string;
  skipped?: boolean;
}
export interface ProjectAgent {
  id: string;
  kind: "version" | "integration";
  version_id: string | null;
  name: string;
  position: number;
  status: "planned" | "building" | "checking" | "fixing" | "done" | "failed" | "cancelled";
  tool_calls: number;
  fix_attempts: number;
  checks: CheckResult[];
  error: string | null;
}
export interface ProjectFile {
  path: string;
  action: "created" | "modified";
}
export interface Project {
  id: string;
  name: string;
  description: string;
  status: "planning" | "plan_review" | "building" | "integrating" | "done" | "failed" | "cancelled";
  speed: "careful" | "standard";
  auto_approve: boolean;
  auto_paused: boolean;
  auto_paused_everywhere: boolean;
  auto_count_today: number;
  paused: boolean;
  waiting: "budget" | "approval" | "paused" | null;
  call_budget: number;
  calls_used: number;
  root: string | null;
  error: string | null;
  plan: Plan | null;
  agents?: ProjectAgent[];
  files?: ProjectFile[];
  screenshots?: string[];
}
export interface ProjectLog {
  id: number;
  agent_id: string | null;
  ts: string;
  level: string;
  message: string;
}
export interface ActivityEntry {
  ts: string;
  type: string;
  message: string;
  data: Record<string, unknown>;
}
export interface ChatMessage {
  id?: string;
  role: "user" | "assistant" | "event";
  content: string;
  created_at?: string;
  tool_calls?: ToolCallInfo[];
}
export interface ToolCallInfo {
  name: string;
  ok: boolean;
  error?: string | null;
  action_id?: string;
}
export interface Memory {
  id: number;
  created_at: string;
  category: "preference" | "project" | "decision" | "fact";
  content: string;
  source: "user" | "agent";
  active: boolean;
}
export interface VoiceStatus {
  server_stt: boolean;
  max_seconds: number;
  wake_word: { enabled: boolean; running: boolean; error: string | null; model?: string };
}
export interface StatusInfo {
  status: string;
  version: string;
  uptime_seconds: number;
  pending_approvals: number;
  gemini: { configured: boolean; provider?: string; reachable: boolean | null; last_check: string | null };
  role?: "local" | "cloud";
  // cloud server: the laptop link and the changes waiting for the laptop
  laptop?: { connected: boolean; last_seen: string | null; queued: number; queued_jobs: string[] };
  // laptop: its link to the cloud server
  cloud_link?: { url: string; connected: boolean; last_error: string | null };
}

/** FastAPI error detail: a string, a {message, errors} object (Agent Factory validation), or a list (422). */
export function errorText(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; errors?: string[] };
    return d.errors && d.errors.length ? `${d.message} ${d.errors.join("; ")}` : d.message;
  }
  if (Array.isArray(detail) && detail.length) {
    return detail.map((e) => (e && typeof e === "object" && "msg" in e ? String((e as { msg: unknown }).msg) : String(e))).join("; ");
  }
  return `Request failed (${status}).`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError("Cannot reach the JARVIS server.", 0);
  }
  if (res.status === 401) {
    window.dispatchEvent(new Event("jarvis:unauthorized"));
    throw new ApiError("Invalid or missing token.", 401);
  }
  const text = await res.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON body */
  }
  if (!res.ok) {
    throw new ApiError(errorText((body as { detail?: unknown } | null)?.detail, res.status), res.status);
  }
  return body as T;
}

/** Checks a token against the server WITHOUT storing it. Resolves true if accepted. */
export async function verifyToken(token: string): Promise<boolean> {
  try {
    const res = await fetch("/api/activity?limit=1", { headers: { Authorization: `Bearer ${token.trim()}` } });
    if (res.status === 401) return false;
    if (!res.ok) {
      let detail = `Server returned ${res.status}.`;
      try {
        const body = await res.json();
        if (typeof body?.detail === "string") detail = body.detail; // e.g. the lockout message
      } catch {
        /* keep the generic message */
      }
      throw new ApiError(detail, res.status);
    }
    return true;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError("Cannot reach the JARVIS server.", 0);
  }
}

export interface WhatsAppStatus {
  enabled: boolean;
  linked?: boolean;
  linked_at?: string | null;
  linking?: boolean;
  qr?: string | null;
  error?: string | null;
  sent_today?: number;
  daily_cap?: number;
}

export const api = {
  status: () => request<StatusInfo>("/api/status"),
  history: () => request<{ messages: ChatMessage[] }>("/api/chat/history?limit=100"),
  chat: (message: string, input: "text" | "voice" = "text") =>
    request<{ reply: string; reply_id: string; tool_calls: ToolCallInfo[]; hit_limit: boolean }>("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, input }),
    }),
  voiceStatus: () =>
    request<VoiceStatus>("/api/voice/status"),
  transcribe: (audio: Blob) =>
    request<{ text: string; empty: boolean }>("/api/voice/transcribe", {
      method: "POST",
      headers: { "Content-Type": audio.type || "audio/wav" },
      body: audio,
    }),
  approvals: () => request<{ approvals: Approval[] }>("/api/approvals?status=pending"),
  recentDecided: () => request<{ approvals: Approval[] }>("/api/approvals?status="),
  approve: (id: string, confirm_name?: string) =>
    request<{ approval: Approval; assistant_reply: string | null; assistant_reply_id: string | null }>(`/api/approvals/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(confirm_name === undefined ? {} : { confirm_name }),
    }),
  reject: (id: string) =>
    request<{ approval: Approval; assistant_reply: string | null; assistant_reply_id: string | null }>(`/api/approvals/${id}/reject`, { method: "POST" }),
  approveBatch: (ids: string[]) =>
    request<{ approvals: Approval[]; assistant_reply: string | null; assistant_reply_id: string | null }>("/api/approvals/batch/approve", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
  activity: (limit = 200) => request<{ entries: ActivityEntry[] }>(`/api/activity?limit=${limit}`),
  memories: (q?: string) =>
    request<{ memories: Memory[] }>(`/api/memories${q && q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`),
  forgetMemory: (id: number) => request<{ memory: Memory }>(`/api/memories/${id}`, { method: "DELETE" }),
  whatsapp: () => request<WhatsAppStatus>("/api/whatsapp"),
  whatsappLink: () => request<WhatsAppStatus>("/api/whatsapp/link", { method: "POST" }),
  whatsappCancelLink: () => request<{ ok: boolean }>("/api/whatsapp/link/cancel", { method: "POST" }),
  whatsappUnlink: () => request<WhatsAppStatus>("/api/whatsapp/unlink", { method: "POST" }),
  changeToken: (current_token: string, new_token: string) =>
    request<{ ok: boolean }>("/api/settings/token", { method: "POST", body: JSON.stringify({ current_token, new_token }) }),
  sensitiveFolders: () => request<{ folders: string[] }>("/api/settings/sensitive-folders"),
  addSensitiveFolder: (path: string) =>
    request<{ folder: string }>("/api/settings/sensitive-folders", { method: "POST", body: JSON.stringify({ path }) }),
  projects: () => request<{ projects: Project[]; auto_paused_everywhere: boolean }>("/api/projects"),
  project: (id: string) => request<{ project: Project }>(`/api/projects/${id}`),
  createProject: (body: { description: string; name?: string; speed: string; call_budget?: number }) =>
    request<{ project: Project }>("/api/projects", { method: "POST", body: JSON.stringify(body) }),
  savePlan: (id: string, plan: Plan) =>
    request<{ project: Project }>(`/api/projects/${id}/plan`, { method: "POST", body: JSON.stringify({ plan }) }),
  projectAction: (id: string, action: "approve-plan" | "pause" | "resume" | "cancel") =>
    request<{ project: Project }>(`/api/projects/${id}/${action}`, { method: "POST" }),
  continueProject: (id: string, add_calls: number) =>
    request<{ project: Project }>(`/api/projects/${id}/continue`, { method: "POST", body: JSON.stringify({ add_calls }) }),
  setAutoApprove: (id: string, enabled: boolean, confirm = false) =>
    request<{ project: Project }>(`/api/projects/${id}/auto-approve`, {
      method: "POST",
      body: JSON.stringify({ enabled, confirm }),
    }),
  pauseAutoApprove: (id: string, paused: boolean) =>
    request<{ project: Project }>(`/api/projects/${id}/auto-approve/pause`, {
      method: "POST",
      body: JSON.stringify({ paused }),
    }),
  pauseAllAuto: (paused: boolean) =>
    request<{ auto_paused_everywhere: boolean }>("/api/projects/auto-approve/pause-all", {
      method: "POST",
      body: JSON.stringify({ paused }),
    }),
  projectLogs: (id: string, agentId?: string) =>
    request<{ logs: ProjectLog[] }>(`/api/projects/${id}/logs${agentId ? `?agent_id=${agentId}` : ""}`),
  removeSensitiveFolder: (path: string) =>
    request<{ folder: string }>("/api/settings/sensitive-folders", { method: "DELETE", body: JSON.stringify({ path }) }),
};
