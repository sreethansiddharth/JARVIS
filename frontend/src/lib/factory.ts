// Agent Factory API client (v1.6). Same auth and error handling as lib/api.ts.
import { ApiError, errorText, getToken } from "./api";

export interface Org {
  id: string;
  name: string;
  industry: string;
  size_range: string;
  goals: string;
  constraints: string;
  monthly_call_budget: number;
  created_at: string;
}
export interface Job {
  id: string;
  kind: string;
  status: "queued" | "running" | "done" | "failed";
  error: string | null;
}
export interface Usage {
  calls: number;
  tokens_est: number;
  budget: number;
  remaining: number;
  estimated_cost: number | null;
  note: string;
  by_purpose: Record<string, { calls: number; tokens_est: number }>;
}
export interface RunBrief {
  id: string;
  agent_id: string;
  agent_name: string;
  version: number;
  mode: "production" | "sandbox";
  status: "queued" | "running" | "succeeded" | "failed" | "needs_review" | "cancelled";
  calls: number;
  tokens_est: number;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  parent_run_id: string | null;
  review: { reason: string; status: "open" | "resolved"; decision?: string; note?: string } | null;
}
export interface TraceStep {
  type: "model" | "tool" | "member" | "route";
  step?: number;
  tool?: string;
  tool_calls?: string[];
  args?: Record<string, unknown>;
  ok?: boolean;
  error?: string | null;
  ms?: number;
  agent?: string;
  status?: string;
  to?: string;
  reason?: string;
  action_id?: string;
  simulated?: boolean;
}
export interface Run extends RunBrief {
  input: Record<string, string>;
  output: unknown;
  trace: TraceStep[];
  children: RunBrief[];
  approvals?: { id: string; summary: string; status: string }[];
}
export interface Overview {
  org: Org;
  agents: Record<string, number>;
  deployed: { id: string; name: string; template_id: string }[];
  recent_runs: RunBrief[];
  review_queue: number;
  pending_approvals: number;
  documents: Record<string, number>;
  usage: Usage;
  warnings: string[];
  killed: boolean;
  profile_status: "draft" | "approved" | null;
}
export interface Doc {
  id: string;
  filename: string;
  ext: string;
  size: number;
  version: number;
  status: "queued" | "processing" | "ready" | "failed";
  error: string | null;
  chars: number;
  chunk_count: number;
  created_at: string;
  preview?: { chunk: number; location: string; text: string }[];
}
export interface SearchHit {
  source_id: string;
  source: string;
  text: string;
  score: number;
}
export interface Question {
  id: number;
  topic: string;
  question: string;
  origin: "guided" | "followup";
  answer: string | null;
}
export interface ProfileData {
  summary: string;
  facts: { statement: string; evidence: string[] }[];
  assumptions: { statement: string; basis?: string }[];
  unknowns: { question: string; why_it_matters?: string }[];
  workflows: { name: string; description: string; steps?: string[]; actors?: string[]; systems?: string[]; volume?: string; pain_points?: string[]; evidence?: string[] }[];
  departments?: { name: string; roles?: string[] }[];
  systems?: string[];
  constraints?: string[];
  risks?: string[];
  evidence_labels?: Record<string, string>;
  generated?: { facts_moved_to_assumptions?: number; ai_generated?: boolean; edited_by_user?: boolean };
}
export interface Profile {
  id: string;
  version: number;
  status: "draft" | "approved";
  profile: ProfileData;
  created_at: string;
}
export interface Discovery {
  questions: Question[];
  profile: Profile | null;
  profiles: Profile[];
  jobs: Record<string, Job | null>;
}
export interface Opportunity {
  id: string;
  status: "proposed" | "approved" | "dismissed";
  score: number;
  ratings: Record<string, number>;
  agent_id: string | null;
  data: {
    title: string;
    problem: string;
    workflow?: string;
    evidence: string[];
    assumptions?: string[];
    benefits?: string;
    risks?: string[];
    dependencies?: string[];
    unknowns?: string[];
    success_metrics?: string[];
    suggested_template: string;
    rating_reasons?: Record<string, string>;
  };
  explanation: { criterion: string; label: string; rating: number; weight: number; direction: string }[];
  evidence_labels?: Record<string, string>;
}
export interface TemplateInfo {
  id: string;
  version: number;
  name: string;
  description: string;
  inputs: { name: string; type: string; required: boolean }[];
  allowed_tools: string[];
  default_tools: string[];
  default_params: Record<string, unknown>;
}
export interface Catalog {
  templates: TemplateInfo[];
  tools: { name: string; permission: "read" | "write"; description: string; version: number }[];
  criteria: { id: string; label: string; higher_is_better: boolean }[];
}
export interface AgentRow {
  id: string;
  name: string;
  description: string;
  template_id: string;
  status: "draft" | "testing" | "approved" | "deployed" | "paused" | "retired";
  current_version: number;
  deployed_version: number | null;
  created_at: string;
}
export interface AgentConfig {
  schema_version: string;
  template: { id: string; version: number };
  name: string;
  purpose: string;
  instructions: string;
  params: Record<string, unknown>;
  inputs: { name: string; type: string; required: boolean }[];
  outputs: Record<string, unknown>;
  knowledge_sources: { source_type: string; scope: string; document_ids?: string[] }[];
  tools: { name: string; permission: "read" | "write" }[];
  policies: { max_steps: number; timeout_seconds: number; max_retries: number; require_approval_for_external_writes: boolean; allow_arbitrary_code: boolean };
  evaluation: { required: boolean };
}
export interface AgentVersion {
  id: string;
  version: number;
  config: AgentConfig;
  locked: boolean;
  eval_status: "untested" | "running" | "passed" | "failed";
  last_eval_id: string | null;
  note: string | null;
  created_at: string;
  approved_at: string | null;
}
export interface Check {
  type: string;
  field?: string;
  value?: unknown;
  text?: string;
}
export interface TestCase {
  id: string;
  name: string;
  kind: "custom" | "security" | "edge";
  mandatory: boolean;
  input: Record<string, string>;
  checks: Check[];
}
export interface EvalCase {
  case_id: string;
  name: string;
  kind: string;
  mandatory: boolean;
  ok: boolean;
  status: string;
  error: string | null;
  run_id: string;
  calls: number;
  checks: { check: Check; ok: boolean; got: unknown }[];
}
export interface Evaluation {
  id: string;
  version: number;
  status: "queued" | "running" | "passed" | "failed" | "error";
  results: EvalCase[] | null;
  metrics: {
    cases: number;
    passed: number;
    failed: number;
    pass_rate: number;
    mandatory_failed: string[];
    valid_output_rate: number | null;
    escalations: number;
    model_calls: number;
    tokens_est: number;
    unsafe_write_attempts: number;
  } | null;
  evaluator_version: string;
  model: string | null;
  error: string | null;
  created_at: string;
}
export interface Gate {
  gate: string;
  ok: boolean;
  detail: string;
}
export interface AgentDetail {
  agent: AgentRow;
  template: TemplateInfo;
  versions: AgentVersion[];
  current: AgentVersion;
  gates: Gate[];
  test_cases: TestCase[];
  evals: Evaluation[];
  runs: RunBrief[];
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(`/api/factory${path}`, { ...init, headers });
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
  if (!res.ok) throw new ApiError(errorText((body as { detail?: unknown } | null)?.detail, res.status), res.status);
  return body as T;
}

const post = <T>(path: string, body?: unknown) =>
  req<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
const o = (oid: string) => `/orgs/${oid}`;

export const factory = {
  catalog: () => req<Catalog>("/templates"),
  status: () => req<{ killed: boolean; llm_configured: boolean }>("/status"),
  killSwitch: (paused: boolean) => post<{ killed: boolean }>("/kill-switch", { paused }),
  orgs: () => req<{ orgs: Org[] }>("/orgs"),
  createOrg: (body: Partial<Org> & { consent: boolean }) => post<{ org: Org }>("/orgs", body),
  overview: (oid: string) => req<Overview>(o(oid)),
  updateOrg: (oid: string, body: Partial<Org>) => post<{ org: Org }>(o(oid), body),
  deleteOrg: (oid: string, confirm_name: string) => post<{ ok: boolean }>(`${o(oid)}/delete`, { confirm_name }),
  jobs: (oid: string) => req<{ jobs: Job[] }>(`${o(oid)}/jobs`),
  documents: (oid: string) => req<{ documents: Doc[] }>(`${o(oid)}/documents`),
  upload: (oid: string, file: File) =>
    req<{ document: Doc }>(`${o(oid)}/documents?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    }),
  document: (oid: string, did: string) => req<{ document: Doc }>(`${o(oid)}/documents/${did}`),
  reprocess: (oid: string, did: string) => post<{ document: Doc }>(`${o(oid)}/documents/${did}/reprocess`),
  deleteDocument: (oid: string, did: string) => req<{ ok: boolean }>(`${o(oid)}/documents/${did}`, { method: "DELETE" }),
  search: (oid: string, q: string) => req<{ results: SearchHit[] }>(`${o(oid)}/search?q=${encodeURIComponent(q)}`),
  discovery: (oid: string) => req<Discovery>(`${o(oid)}/discovery`),
  answer: (oid: string, qid: number, answer: string) => post<{ questions: Question[] }>(`${o(oid)}/discovery/questions/${qid}`, { answer }),
  followups: (oid: string) => post<{ job: Job }>(`${o(oid)}/discovery/followups`),
  generateProfile: (oid: string) => post<{ job: Job }>(`${o(oid)}/profile/generate`),
  editProfile: (oid: string, profile: ProfileData) => post<{ profile: Profile }>(`${o(oid)}/profile`, { profile }),
  approveProfile: (oid: string, version: number) => post<{ profile: Profile }>(`${o(oid)}/profile/${version}/approve`),
  opportunities: (oid: string) => req<{ opportunities: Opportunity[]; weights: Record<string, number>; job: Job | null }>(`${o(oid)}/opportunities`),
  generateOpportunities: (oid: string) => post<{ job: Job }>(`${o(oid)}/opportunities/generate`),
  setWeights: (oid: string, weights: Record<string, number>) => post<{ weights: Record<string, number> }>(`${o(oid)}/weights`, { weights }),
  updateOpportunity: (oid: string, id: string, body: { ratings?: Record<string, number>; status?: string; data?: Record<string, unknown> }) =>
    post<{ opportunity: Opportunity }>(`${o(oid)}/opportunities/${id}`, body),
  approveOpportunity: (oid: string, id: string) => post<{ job: Job }>(`${o(oid)}/opportunities/${id}/approve`),
  agents: (oid: string) => req<{ agents: AgentRow[] }>(`${o(oid)}/agents`),
  createAgent: (oid: string, body: { template_id: string; name: string; purpose: string; instructions?: string; params?: Record<string, unknown> }) =>
    post<AgentDetail>(`${o(oid)}/agents`, body),
  agent: (oid: string, aid: string) => req<AgentDetail>(`${o(oid)}/agents/${aid}`),
  saveConfig: (oid: string, aid: string, config: AgentConfig, note?: string) => post<AgentDetail>(`${o(oid)}/agents/${aid}/config`, { config, note }),
  addTest: (oid: string, aid: string, body: { name: string; input: Record<string, string>; checks: Check[]; mandatory?: boolean }) =>
    post<{ test_case: TestCase }>(`${o(oid)}/agents/${aid}/tests`, body),
  deleteTest: (oid: string, aid: string, tid: string) => req<{ ok: boolean }>(`${o(oid)}/agents/${aid}/tests/${tid}`, { method: "DELETE" }),
  evaluate: (oid: string, aid: string) => post<{ eval: Evaluation }>(`${o(oid)}/agents/${aid}/evaluate`),
  approveVersion: (oid: string, aid: string) => post<AgentDetail>(`${o(oid)}/agents/${aid}/approve`, { confirm: true }),
  deploy: (oid: string, aid: string, version?: number) => post<AgentDetail>(`${o(oid)}/agents/${aid}/deploy`, { confirm: true, version }),
  rollback: (oid: string, aid: string, version: number) => post<AgentDetail>(`${o(oid)}/agents/${aid}/rollback`, { confirm: true, version }),
  agentAction: (oid: string, aid: string, action: "pause" | "resume" | "retire") => post<AgentDetail>(`${o(oid)}/agents/${aid}/${action}`),
  startRun: (oid: string, aid: string, input: Record<string, string>) => post<{ run: Run }>(`${o(oid)}/agents/${aid}/runs`, { input }),
  runs: (oid: string) => req<{ runs: RunBrief[] }>(`${o(oid)}/runs`),
  run: (oid: string, rid: string) => req<{ run: Run }>(`${o(oid)}/runs/${rid}`),
  cancelRun: (oid: string, rid: string) => post<{ run: Run }>(`${o(oid)}/runs/${rid}/cancel`),
  retryRun: (oid: string, rid: string) => post<{ run: Run }>(`${o(oid)}/runs/${rid}/retry`),
  review: (oid: string) => req<{ runs: RunBrief[] }>(`${o(oid)}/review`),
  resolveReview: (oid: string, rid: string, decision: "accepted" | "rejected", note: string) =>
    post<{ run: Run }>(`${o(oid)}/runs/${rid}/review`, { decision, note }),
};

export const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
