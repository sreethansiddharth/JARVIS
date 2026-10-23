import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { crew, parseTasks, type CrewList } from "../src/lib/crew";
import Crew from "../src/pages/Crew";

afterEach(() => vi.restoreAllMocks());

const settings = { autostart: false, auto_safe: false, max_tasks: 10, llm_configured: true };
const list = (over: Partial<CrewList> = {}): CrewList => ({
  id: "b1",
  created_at: "2026-10-23T10:00:00Z",
  source: "chat",
  status: "running",
  auto_safe: false,
  start_action_id: null,
  summary: null,
  finished_at: null,
  tasks: [
    { id: "t1", batch_id: "b1", position: 0, title: "Make a trip folder", status: "waiting", result: null, error: null, model_calls: 1, tool_calls: 1,
      trace: [{ tool: "create_folder", args: { path: "trip" }, ok: false, decision: null, error: null, auto_approved: false, ts: "" }], started_at: null, finished_at: null },
    { id: "t2", batch_id: "b1", position: 1, title: "Find laptop prices", status: "done", result: "**Cheapest:** X", error: null, model_calls: 3, tool_calls: 1,
      trace: [], started_at: null, finished_at: "2026-10-23T10:01:00Z" },
    { id: "t3", batch_id: "b1", position: 2, title: "Draft a message", status: "failed", result: null, error: "Groq rate limit", model_calls: 1, tool_calls: 0,
      trace: [], started_at: null, finished_at: null },
  ],
  ...over,
});

it("parses one task per line and drops list markers", () => {
  expect(parseTasks("- a b\n2) c d\n\n  3 emails to send\n[ ] e f")).toEqual(["a b", "c d", "3 emails to send", "e f"]);
});

it("starts a list with the auto-approve choice", async () => {
  vi.spyOn(crew, "lists").mockResolvedValue({ lists: [], settings });
  const create = vi.spyOn(crew, "create").mockResolvedValue({ list: list() });
  render(<Crew onBack={() => {}} onLogout={() => {}} />);
  const box = await screen.findByLabelText("Tasks, one per line");
  await userEvent.type(box, "Make a trip folder{enter}- Find laptop prices");
  await userEvent.click(screen.getByLabelText(/Auto-approve small safe steps for this list/));
  await userEvent.click(screen.getByRole("button", { name: "Start 2 tasks" }));
  await waitFor(() => expect(create).toHaveBeenCalledWith(["Make a trip folder", "Find laptop prices"], true));
});

it("shows each task's state with cancel, retry and the approval hint", async () => {
  vi.spyOn(crew, "lists").mockResolvedValue({ lists: [list()], settings });
  const retry = vi.spyOn(crew, "retryTask").mockResolvedValue({ list: list() });
  const cancel = vi.spyOn(crew, "cancelTask").mockResolvedValue({ list: list() });
  const onBack = vi.fn();
  render(<Crew onBack={onBack} onLogout={() => {}} />);
  expect(await screen.findByText("Make a trip folder")).toBeInTheDocument();
  expect(screen.getByText("1/3 done")).toBeInTheDocument();
  expect(screen.getByText("Cheapest:")).toBeInTheDocument(); // results render as Markdown
  expect(screen.getByText("Groq rate limit")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Open Approvals" }));
  expect(onBack).toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledWith("t3");
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(cancel).toHaveBeenCalledWith("t1");
  await userEvent.click(screen.getByRole("button", { name: "1 step(s)" }));
  expect(screen.getByText(/create_folder/)).toBeInTheDocument();
});

it("lets a list waiting for its card be started here, and toggles the chat settings", async () => {
  vi.spyOn(crew, "lists").mockResolvedValue({ lists: [list({ status: "awaiting_start", start_action_id: "a1" })], settings });
  const start = vi.spyOn(crew, "start").mockResolvedValue({ list: list() });
  const set = vi.spyOn(crew, "setSettings").mockResolvedValue({ settings: { ...settings, autostart: true } });
  render(<Crew onBack={() => {}} onLogout={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "Start now" }));
  expect(start).toHaveBeenCalledWith("b1");
  await userEvent.click(screen.getByLabelText(/Start them without asking/));
  await waitFor(() => expect(set).toHaveBeenCalledWith({ autostart: true }));
});
