import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import ApprovalPanel from "../src/components/ApprovalPanel";
import { filterEntries } from "../src/components/ActivityLog";
import { api, type Approval, type Plan, type Project } from "../src/lib/api";
import { lines, moveVersion, removeVersion, updateVersion } from "../src/lib/plan";
import Projects from "../src/pages/Projects";

const v = (folder: string, deps: string[] = []) => ({
  name: folder.toUpperCase(),
  folder,
  scope: "scope",
  deliverables: ["d"],
  depends_on: deps,
  checks: ["pytest -q"],
  acceptance: ["a"],
});
const plan: Plan = { name: "demo", versions: [v("a"), v("b", ["a"]), v("c", ["b"])], integration_checks: [] };

const project = (over: Partial<Project> = {}): Project => ({
  id: "p1",
  name: "demo",
  description: "d",
  status: "plan_review",
  speed: "standard",
  auto_approve: false,
  auto_paused: false,
  auto_paused_everywhere: false,
  auto_count_today: 0,
  paused: false,
  waiting: null,
  call_budget: 300,
  calls_used: 12,
  root: null,
  error: null,
  plan,
  agents: [],
  files: [],
  screenshots: [],
  ...over,
});

afterEach(() => vi.restoreAllMocks());

describe("plan helpers", () => {
  it("removes a version and the dependencies on it", () => {
    const p = removeVersion(plan, "b");
    expect(p.versions.map((x) => x.folder)).toEqual(["a", "c"]);
    expect(p.versions[1].depends_on).toEqual([]);
  });
  it("reorders and stays in range", () => {
    expect(moveVersion(plan, "c", -1).versions.map((x) => x.folder)).toEqual(["a", "c", "b"]);
    expect(moveVersion(plan, "a", -1)).toBe(plan);
  });
  it("renames a folder and updates the dependents", () => {
    const p = updateVersion(plan, "a", { folder: "core" });
    expect(p.versions[0].folder).toBe("core");
    expect(p.versions[1].depends_on).toEqual(["core"]);
  });
  it("splits lines", () => expect(lines(" x \n\n y")).toEqual(["x", "y"]));
});

describe("Projects page", () => {
  beforeEach(() => {
    vi.spyOn(api, "projects").mockResolvedValue({ projects: [project()], auto_paused_everywhere: false });
    vi.spyOn(api, "projectLogs").mockResolvedValue({ logs: [] });
  });

  it("shows the plan, lets the user edit, and approves what is on screen", async () => {
    vi.spyOn(api, "project").mockResolvedValue({ project: project() });
    const save = vi.spyOn(api, "savePlan").mockResolvedValue({ project: project() });
    const act = vi.spyOn(api, "projectAction").mockResolvedValue({ project: project({ status: "building" }) });
    const user = userEvent.setup();
    render(<Projects onBack={() => {}} onLogout={() => {}} />);
    await user.click(await screen.findByRole("button", { name: /demo/ }));
    expect(await screen.findByText(/Nothing has been created yet/)).toBeInTheDocument();
    expect(screen.getAllByTestId(/^version-/)).toHaveLength(3);
    await user.click(screen.getByLabelText("Remove b"));
    expect(screen.getAllByTestId(/^version-/)).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: /Approve plan and start/ }));
    await waitFor(() => expect(act).toHaveBeenCalledWith("p1", "approve-plan"));
    const sent = save.mock.calls[0][1];
    expect(sent.versions.map((x) => x.folder)).toEqual(["a", "c"]); // the edited plan was saved first
  });

  it("shows budget, pause and cancel while building, and Continue when the budget runs out", async () => {
    vi.spyOn(api, "project").mockResolvedValue({
      project: project({ status: "building", waiting: "budget", calls_used: 300, root: "C:\ws\demo" }),
    });
    const cont = vi.spyOn(api, "continueProject").mockResolvedValue({ project: project({ status: "building", call_budget: 400 }) });
    const user = userEvent.setup();
    render(<Projects onBack={() => {}} onLogout={() => {}} />);
    await user.click(await screen.findByRole("button", { name: /demo/ }));
    expect(await screen.findByText("300 / 300")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel build" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(cont).toHaveBeenCalledWith("p1", 100);
  });

  it("auto-approval needs an explicit confirmation step", async () => {
    vi.spyOn(api, "project").mockResolvedValue({ project: project({ status: "building" }) });
    const set = vi.spyOn(api, "setAutoApprove").mockResolvedValue({ project: project({ status: "building", auto_approve: true }) });
    const user = userEvent.setup();
    render(<Projects onBack={() => {}} onLogout={() => {}} />);
    await user.click(await screen.findByRole("button", { name: /demo/ }));
    await user.click(await screen.findByRole("button", { name: "Turn on..." }));
    expect(set).not.toHaveBeenCalled(); // one click is not enough
    await user.click(screen.getByRole("button", { name: /Yes, auto-approve new files/ }));
    expect(set).toHaveBeenCalledWith("p1", true, true);
  });

  it("lists the kept files after a cancel", async () => {
    vi.spyOn(api, "project").mockResolvedValue({
      project: project({ status: "cancelled", files: [{ path: "a/mod.py", action: "created" }] }),
    });
    const user = userEvent.setup();
    render(<Projects onBack={() => {}} onLogout={() => {}} />);
    await user.click(await screen.findByRole("button", { name: /demo/ }));
    expect(await screen.findByText(/a\/mod\.py/)).toBeInTheDocument();
    expect(screen.getByText(/kept on disk/)).toBeInTheDocument();
  });
});

describe("approvals and activity for projects", () => {
  const base: Approval = {
    id: "a1", created_at: "", expires_at: "", tool: "write_file", risk: "write", arguments: {}, summary: "Create x", paths: [],
    preview: null, tier: 1, mode: "batch", project: "p", status: "pending", result: null, requires_confirmation: false,
    confirm_target: null, agent_label: "Core",
  };
  it("shows the agent and a Pause auto-approval button", async () => {
    const onPauseAuto = vi.fn();
    render(
      <ApprovalPanel approvals={[base]} busy={new Set()} error={null} onApprove={vi.fn()} onReject={vi.fn()}
        onApproveBatch={vi.fn()} autoActive onPauseAuto={onPauseAuto} />,
    );
    expect(screen.getByText("Agent: Core")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Pause auto-approval" }));
    expect(onPauseAuto).toHaveBeenCalled();
  });
  it("filters auto-approved activity", () => {
    const e = (tag?: string) => ({ ts: "", type: "action_approved", message: "m", data: tag ? { tag } : {} });
    expect(filterEntries([e("auto-approved"), e()], "auto-approved")).toHaveLength(1);
  });
});
