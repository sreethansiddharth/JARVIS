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
  brain?: BrainInfo; // v1.11: proposed by the brain
  influenced?: boolean; // v1.17: proposed after reading outside content and it sends data out
}
export interface BrainStatus {
  enabled: boolean;
  dry_run: boolean;
  schedule_on: boolean;
  schedule_time: string;
  killed: boolean;
  running: boolean;
  usage_today: { calls: number; tokens: number };
  caps: { calls: number; tokens_estimated: number; iterations: number; tool_calls: number; timeout_seconds: number };
  llm_configured: boolean;
  notes_file: string;
}
export interface BrainProposal {
  action_id: string;
  tool: string;
  brain_tier: number;
  description: string | null;
  reason: string | null;
  sensitive: string[];
  influenced: boolean;
  copied_external: boolean;
  dry_run: boolean;
  decision: string | null;
}
export interface BrainRun {
  id: string;
  started_at: string;
  trigger: string;
  status: "running" | "done" | "stopped" | "failed";
  dry_run: boolean;
  stop_reason: string | null;
  report: string | null;
  read_external: boolean;
  reads: { tool: string; args: Record<string, unknown>; ok: boolean }[];
  flags: { source: string; concern: string }[];
  model_calls: number;
  tool_calls: number;
  est_tokens: number;
  finished_at: string | null;
  proposals?: BrainProposal[];
}
export interface BrainPattern {
  tool: string;
  influenced: boolean;
  approved: number;
  rejected: number;
  expired: number;
  failed: number;
  pending: number;
}
export interface BrainInfo {
  run_id: string;
  tier: number;
  description: string | null;
  reason: string | null;
  sensitive: string[];
  influenced: boolean;
  copied_external: boolean;
  dry_run: boolean;
  args: Record<string, unknown>;
  has_hidden: boolean;
  needs_content_confirm: boolean;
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
/** v1.20 think -> verify -> finalize: one model drafts, a second checks, a third writes the final answer. */
export interface AnswerReview {
  status: "verified" | "fixed" | "unchecked";
  verdict?: "correct" | "minor_issues" | "wrong";
  issues?: { problem: string; fix: string }[];
  confidence?: number;
  reason?: string;
  thinker?: string;
  verifier?: string;
  finalizer?: string;
}
export interface ChatMessage {
  id?: string;
  role: "user" | "assistant" | "event";
  content: string;
  created_at?: string;
  tool_calls?: ToolCallInfo[];
  review?: AnswerReview | null; // v1.20: what the verifier model found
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
// v1.19 dashboard tiles and the AI Radar
export interface SystemStats {
  cpu: number | null;
  memory: number | null;
  gpu: string | null;
  network: number | null; // KB/s
  model: string | null;
  provider: string;
  agents: { name: string; state: string; detail?: string | null }[];
}
export interface RadarItem {
  id: string;
  url: string;
  source: string;
  title: string;
  published: string;
  created_at: string;
  relevant: boolean;
  fit: number;
  gist: string;
  for_jarvis: string;
  effort: string;
  risk: string;
  brief: string;
  suspicious: boolean;
  status: "new" | "dismissed" | "proposed" | "building" | "testing" | "ready" | "merged" | "discarded" | "failed";
  diffstat: string | null;
  report: string | null;
  error: string | null;
}
export interface RadarInfo {
  scanning: boolean;
  last_scan: string | null;
  last_error: string | null;
  can_build: boolean;
  llm: boolean;
  items: RadarItem[];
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
  // JSON by default; a FormData upload sets its own multipart boundary, so it must not be overridden
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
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

export interface Briefing {
  name: string;
  text: string;
  items: { kind: string; count?: number }[];
  generated_at: string;
}

export interface StudyDocument {
  id: string;
  name: string;
  path: string;
  toc_source: "pdf" | "headings" | "generated" | "pages";
  pages: number;
  leaves: number;
  added_at: string;
}
export interface StudySection {
  id: string;
  level: number;
  path_str: string;
  title: string;
  page_start: number;
  page_end: number;
  is_leaf: number | boolean;
}
export interface StudyAnswer {
  found: boolean;
  answer: string;
  spoken: string;
  citation: string;
  sections: { section_id: string; doc_name: string; path: string; pages: string }[];
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  last_message: string;
  messages: number;
  busy: boolean;
}

export interface Reminder {
  id: string;
  created_at: string;
  due_at: string;
  due_label: string;
  text: string;
  source: string | null;
  status: "scheduled" | "done" | "cancelled";
}

export interface GmailStatus {
  available: boolean;
  configured?: boolean;
  connected?: boolean;
  email?: string | null;
  scope?: string;
  connecting?: boolean;
  error?: string | null;
}

export const api = {
  status: () => request<StatusInfo>("/api/status"),
  briefing: () => request<Briefing>("/api/briefing"),
  trifecta: () =>
    request<{ tools: { tool: string; private: boolean; untrusted: boolean; outbound: boolean; known: boolean }[] }>("/api/safety/trifecta"),
  reminders: () => request<{ reminders: Reminder[] }>("/api/reminders"),
  checkinsDue: () => request<{ asked: { id: string; about: string; text: string }[] }>("/api/checkins/due", { method: "POST" }),
  cancelReminder: (id: string) => request<{ reminder: Reminder }>(`/api/reminders/${id}/cancel`, { method: "POST" }),
  system: () => request<SystemStats>("/api/system"),
  radar: () => request<RadarInfo>("/api/radar"),
  radarScan: () => request<{ fetched: number; added: number; worth_it: number }>("/api/radar/scan", { method: "POST" }),
  radarPropose: (id: string) => request<{ ok?: boolean; status?: string; error?: string }>(`/api/radar/${id}/propose`, { method: "POST" }),
  radarDismiss: (id: string) => request<RadarItem>(`/api/radar/${id}/dismiss`, { method: "POST" }),
  radarDiscard: (id: string) => request<RadarItem>(`/api/radar/${id}/discard`, { method: "POST" }),
  rateReply: (conversation_id: string, reply: string, rating: 1 | -1, comment = "") =>
    request<{ ok: boolean }>("/api/chat/feedback", { method: "POST", body: JSON.stringify({ conversation_id, reply, rating, comment }) }),
  feedback: () => request<{ up: number; down: number; notes: string[] }>("/api/feedback"),
  naturalVoice: () => request<{ state: string; voices: string[]; terms_url: string | null }>("/api/voice/natural"),
  history: (conversation_id = "main") =>
    request<{ messages: ChatMessage[] }>(`/api/chat/history?limit=100&conversation_id=${encodeURIComponent(conversation_id)}`),
  chat: (message: string, input: "text" | "voice" | "conversation" = "text", conversation_id = "main", heard_while_speaking = false) =>
    request<{ reply: string; reply_id: string; tool_calls: ToolCallInfo[]; hit_limit: boolean; cards?: { id: string; content: string }[]; review?: AnswerReview | null }>("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, input, conversation_id, ...(heard_while_speaking ? { heard_while_speaking } : {}) }),
    }),
  conversations: () => request<{ conversations: Conversation[] }>("/api/conversations"),
  studyDocuments: () => request<{ documents: StudyDocument[] }>("/api/study/documents"),
  studyToc: (id: string) => request<{ sections: StudySection[] }>(`/api/study/documents/${id}/toc`),
  studyDelete: (id: string) => request<{ action_id: string; summary: string }>(`/api/study/documents/${id}/delete`, { method: "POST" }),
  studyAsk: (question: string, mode: "explain" | "quick" = "explain") =>
    request<StudyAnswer>("/api/study/ask", { method: "POST", body: JSON.stringify({ question, mode }) }),
  studyUpload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ uploaded: string; action_id: string; summary: string }>("/api/study/upload", { method: "POST", body: form });
  },
  newConversation: () => request<{ conversation: Conversation }>("/api/conversations", { method: "POST" }),
  renameConversation: (id: string, title: string) =>
    request<{ conversation: Conversation }>(`/api/conversations/${id}/rename`, { method: "POST", body: JSON.stringify({ title }) }),
  deleteConversation: (id: string) => request<{ ok: boolean }>(`/api/conversations/${id}`, { method: "DELETE" }),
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
  approve: (id: string, confirm_name?: string, confirm_content?: boolean) =>
    request<{ approval: Approval; assistant_reply: string | null; assistant_reply_id: string | null }>(`/api/approvals/${id}/approve`, {
      method: "POST",
      body: JSON.stringify({ ...(confirm_name === undefined ? {} : { confirm_name }), ...(confirm_content ? { confirm_content: true } : {}) }),
    }),
  brainKill: (on: boolean) => request<BrainStatus>("/api/brain/kill", { method: "POST", body: JSON.stringify({ on }) }),
  brainStatus: () => request<BrainStatus>("/api/brain/status"),
  brainSettings: (s: Partial<Pick<BrainStatus, "enabled" | "dry_run" | "schedule_on" | "schedule_time">>) =>
    request<BrainStatus>("/api/brain/settings", { method: "POST", body: JSON.stringify(s) }),
  brainRun: () => request<{ run: BrainRun }>("/api/brain/run", { method: "POST" }),
  brainRuns: () => request<{ runs: BrainRun[] }>("/api/brain/runs"),
  brainPatterns: () => request<{ patterns: BrainPattern[] }>("/api/brain/patterns"),
  brainNotes: () => request<{ notes: string }>("/api/brain/notes"),
  brainReveal: (id: string) => request<{ action_id: string; arguments: Record<string, unknown> }>(`/api/brain/proposals/${id}/reveal`),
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
  gmail: () => request<GmailStatus>("/api/gmail/status"),
  gmailClient: (client_id: string, client_secret: string) =>
    request<GmailStatus>("/api/gmail/client", { method: "POST", body: JSON.stringify({ client_id, client_secret }) }),
  gmailConnect: () => request<GmailStatus & { url: string }>("/api/gmail/connect", { method: "POST" }),
  gmailDisconnect: () => request<GmailStatus>("/api/gmail/disconnect", { method: "POST" }),
  gmailForget: () => request<GmailStatus>("/api/gmail/forget", { method: "POST" }),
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

/** v1.18 natural voice: WAV audio of `text` from the server, or null (the caller falls back to the browser voice). */
export async function fetchSpeech(text: string, voice = "daniel"): Promise<Blob | null> {
  const token = getToken();
  try {
    const res = await fetch("/api/voice/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ text, voice }),
    });
    return res.ok ? await res.blob() : null;
  } catch {
    return null;
  }
}
