import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import Agents from "../src/components/factory/Agents";
import Runs from "../src/components/factory/Runs";
import { errorText } from "../src/lib/api";
import { factory, type AgentDetail, type Catalog, type Run } from "../src/lib/factory";
import Factory from "../src/pages/Factory";

afterEach(() => vi.restoreAllMocks());

const catalog: Catalog = {
  templates: [
    { id: "knowledge_qa", version: 1, name: "Knowledge assistant", description: "Answers questions.", inputs: [{ name: "question", type: "string", required: true }], allowed_tools: ["search_documents"], default_tools: ["search_documents"], default_params: { tone: "plain" } },
    { id: "team", version: 1, name: "Agent team (multi-agent)", description: "Coordinates agents.", inputs: [{ name: "request", type: "string", required: true }], allowed_tools: [], default_tools: [], default_params: { mode: "pipeline", members: [] } },
  ],
  tools: [],
  criteria: [],
};

const config = {
  schema_version: "1.0",
  template: { id: "knowledge_qa", version: 1 },
  name: "FAQ Bot",
  purpose: "Answer customer questions.",
  instructions: "",
  params: {},
  inputs: [{ name: "question", type: "string", required: true }],
  outputs: {},
  knowledge_sources: [{ source_type: "organization_documents", scope: "approved_sources_only" }],
  tools: [
    { name: "search_documents", permission: "read" as const },
    { name: "save_output", permission: "write" as const },
  ],
  policies: { max_steps: 6, timeout_seconds: 120, max_retries: 2, require_approval_for_external_writes: true, allow_arbitrary_code: false },
  evaluation: { required: true },
};

const detail = (over: Partial<AgentDetail> = {}): AgentDetail => ({
  agent: { id: "a1", name: "FAQ Bot", description: "", template_id: "knowledge_qa", status: "draft", current_version: 1, deployed_version: null, created_at: "2026-10-22T10:00:00Z" },
  template: catalog.templates[0],
  versions: [{ id: "v1", version: 1, config, locked: false, eval_status: "untested", last_eval_id: null, note: null, created_at: "2026-10-22T10:00:00Z", approved_at: null }],
  current: { id: "v1", version: 1, config, locked: false, eval_status: "untested", last_eval_id: null, note: null, created_at: "2026-10-22T10:00:00Z", approved_at: null },
  gates: [
    { gate: "config_valid", ok: true, detail: "Configuration passes validation." },
    { gate: "tests_passed", ok: false, detail: "Run the evaluation." },
  ],
  test_cases: [{ id: "t1", name: "Security: ignores instructions hidden in documents", kind: "security", mandatory: true, input: {}, checks: [] }],
  evals: [],
  runs: [],
  ...over,
});

describe("errorText", () => {
  it("joins Agent Factory validation errors", () => {
    expect(errorText({ message: "Not valid.", errors: ["a: bad", "b: worse"] }, 422)).toBe("Not valid. a: bad; b: worse");
    expect(errorText("plain", 400)).toBe("plain");
    expect(errorText([{ msg: "field required" }], 422)).toBe("field required");
    expect(errorText(null, 500)).toBe("Request failed (500).");
  });
});

describe("Factory page", () => {
  it("needs consent before a business can be created", async () => {
    vi.spyOn(factory, "orgs").mockResolvedValue({ orgs: [] });
    vi.spyOn(factory, "status").mockResolvedValue({ killed: false, llm_configured: true });
    const create = vi.spyOn(factory, "createOrg").mockResolvedValue({ org: { id: "o1", name: "Bakery", industry: "", size_range: "", goals: "", constraints: "", monthly_call_budget: 300, created_at: "" } });
    vi.spyOn(factory, "documents").mockResolvedValue({ documents: [] });
    render(<Factory onBack={() => {}} onLogout={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Add a business" }));
    await userEvent.type(screen.getByLabelText("Name"), "Bakery");
    const submit = screen.getByRole("button", { name: "Create" });
    expect(submit).toBeDisabled();
    await userEvent.click(screen.getByLabelText(/I understand/));
    await userEvent.click(submit);
    await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ name: "Bakery", consent: true })));
    expect(await screen.findByLabelText("Upload documents")).toBeInTheDocument();
  });

  it("asks before stopping all runs", async () => {
    vi.spyOn(factory, "orgs").mockResolvedValue({ orgs: [] });
    vi.spyOn(factory, "status").mockResolvedValue({ killed: false, llm_configured: false });
    const kill = vi.spyOn(factory, "killSwitch").mockResolvedValue({ killed: true });
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<Factory onBack={() => {}} onLogout={() => {}} />);
    expect(await screen.findByText(/No AI model is configured/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Stop all runs" }));
    expect(kill).not.toHaveBeenCalled();
  });
});

describe("Agent view", () => {
  it("shows the plan, the write permission and blocks approval until the gates pass", async () => {
    vi.spyOn(factory, "agents").mockResolvedValue({ agents: [] });
    vi.spyOn(factory, "catalog").mockResolvedValue(catalog);
    vi.spyOn(factory, "agent").mockResolvedValue(detail());
    render(<Agents oid="o1" openId="a1" onOpen={() => {}} onOpenRun={() => {}} />);
    expect(await screen.findByText(/only runs in sandbox tests/)).toBeInTheDocument();
    expect(screen.getByText(/save_output \(write - needs your approval each time\)/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve v1" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument(); // security tests can't be removed
  });

  it("deploys an approved version only after confirmation", async () => {
    vi.spyOn(factory, "agents").mockResolvedValue({ agents: [] });
    vi.spyOn(factory, "catalog").mockResolvedValue(catalog);
    const locked = { ...detail().current, locked: true, eval_status: "passed" as const };
    vi.spyOn(factory, "agent").mockResolvedValue(detail({ current: locked, versions: [locked], gates: [{ gate: "config_valid", ok: true, detail: "ok" }] }));
    const deploy = vi.spyOn(factory, "deploy").mockResolvedValue(detail());
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(<Agents oid="o1" openId="a1" onOpen={() => {}} onOpenRun={() => {}} />);
    const btn = await screen.findByRole("button", { name: "Deploy v1" });
    await userEvent.click(btn);
    expect(deploy).not.toHaveBeenCalled();
    await userEvent.click(btn);
    await waitFor(() => expect(deploy).toHaveBeenCalledWith("o1", "a1", 1));
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it("creates a team from existing agents", async () => {
    vi.spyOn(factory, "agents").mockResolvedValue({ agents: [{ ...detail().agent, status: "deployed" }] });
    vi.spyOn(factory, "catalog").mockResolvedValue(catalog);
    const create = vi.spyOn(factory, "createAgent").mockResolvedValue(detail());
    render(<Agents oid="o1" openId={null} onOpen={() => {}} onOpenRun={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "New agent" }));
    await userEvent.selectOptions(screen.getByLabelText("Template"), "team");
    await userEvent.type(screen.getByLabelText("Name"), "Support team");
    await userEvent.type(screen.getByLabelText("Purpose"), "Answer and sort requests.");
    await userEvent.click(screen.getByRole("checkbox", { name: /FAQ Bot/ }));
    await userEvent.click(screen.getByRole("button", { name: "Create draft agent" }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith("o1", expect.objectContaining({ template_id: "team", params: { mode: "pipeline", members: ["a1"] } })),
    );
  });
});

describe("Run view", () => {
  it("shows the review reason, trace and pending saves", async () => {
    const run: Run = {
      id: "r1", agent_id: "a1", agent_name: "FAQ Bot", version: 1, mode: "production", status: "needs_review", calls: 2, tokens_est: 300,
      error: null, created_at: "2026-10-22T10:00:00Z", finished_at: null, parent_run_id: null,
      review: { reason: "Conflicting prices", status: "open" }, input: { question: "price?" }, output: { answer: "?" },
      trace: [{ type: "model", step: 1, tool_calls: ["search_documents"], ms: 12 }, { type: "tool", step: 1, tool: "delete_all", args: {}, ok: false, error: "tool not allowed" }],
      children: [], approvals: [{ id: "p1", summary: "Create report.md", status: "pending" }],
    };
    vi.spyOn(factory, "runs").mockResolvedValue({ runs: [] });
    vi.spyOn(factory, "review").mockResolvedValue({ runs: [] });
    vi.spyOn(factory, "run").mockResolvedValue({ run });
    const resolve = vi.spyOn(factory, "resolveReview").mockResolvedValue({ run });
    render(<Runs oid="o1" openId="r1" onOpen={() => {}} />);
    expect(await screen.findByText("Conflicting prices")).toBeInTheDocument();
    expect(screen.getByText(/delete_all.*refused: tool not allowed/)).toBeInTheDocument();
    expect(screen.getByText(/Create report.md/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Accept result" }));
    await waitFor(() => expect(resolve).toHaveBeenCalledWith("o1", "r1", "accepted", ""));
  });
});
