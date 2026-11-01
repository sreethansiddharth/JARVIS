import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import ClaudeQuestions, { answerFor } from "../src/components/ClaudeQuestions";
import { claude, type ClaudeProject, type ClaudeQuestion } from "../src/lib/claudeCode";
import ClaudeProjects from "../src/pages/ClaudeProjects";

afterEach(() => vi.restoreAllMocks());

const question = (over: Partial<ClaudeQuestion> = {}): ClaudeQuestion => ({
  id: "q1",
  session_id: "s1",
  created_at: "2026-10-26T10:00:00Z",
  questions: [
    { question: "Which platform?", header: "Platform", multiSelect: false, options: [{ label: "Web" }, { label: "Mobile" }] },
    { question: "Which extras?", header: "Extras", multiSelect: true, options: [{ label: "Dark mode" }, { label: "Charts" }] },
  ],
  answers: null,
  status: "pending",
  answered_at: null,
  project: "habit-tracker",
  ...over,
});

const project = (over: Partial<ClaudeProject> = {}): ClaudeProject => ({
  id: "s1",
  created_at: "2026-10-26T10:00:00Z",
  source: "chat",
  name: "habit-tracker",
  idea: "Track habits",
  folder: "C:\\ws\\habit-tracker",
  status: "done",
  auto_edits: true,
  start_action_id: null,
  claude_session_id: "abc",
  result: "**Built it.**",
  error: null,
  turns: 12,
  log: [{ ts: "", kind: "claude", text: "Writing REQUIREMENTS.md" }],
  questions: [],
  started_at: null,
  finished_at: null,
  ...over,
});

it("builds answers from picked options and typed text", () => {
  const [single, multi] = question().questions;
  expect(answerFor(single, ["Web"], "")).toBe("Web");
  expect(answerFor(single, ["Web"], "Desktop app")).toBe("Desktop app");
  expect(answerFor(multi, ["Dark mode", "Charts"], "")).toBe("Dark mode, Charts");
  expect(answerFor(multi, ["Charts"], "Export")).toBe("Charts, Export");
  expect(answerFor(multi, [], "")).toBe("");
});

it("sends the answer only once every question is answered", async () => {
  const onAnswer = vi.fn().mockResolvedValue(undefined);
  render(<ClaudeQuestions questions={[question()]} onAnswer={onAnswer} />);
  const send = screen.getByRole("button", { name: "Send answer to Claude" });
  await userEvent.click(screen.getByRole("button", { name: /Mobile/ }));
  expect(send).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: /Dark mode/ }));
  await userEvent.click(screen.getByRole("button", { name: /Charts/ }));
  await userEvent.click(send);
  expect(onAnswer).toHaveBeenCalledWith("q1", { "Which platform?": "Mobile", "Which extras?": "Dark mode, Charts" });
});

it("creates a project and sends a follow-up to a finished one", async () => {
  vi.spyOn(claude, "projects").mockResolvedValue({ projects: [project()], info: { available: true, max_live: 3, workspace: "C:\\ws" } });
  const create = vi.spyOn(claude, "create").mockResolvedValue({ project: project({ status: "running" }) });
  const message = vi.spyOn(claude, "message").mockResolvedValue({ project: project({ status: "running" }) });
  render(<ClaudeProjects onBack={() => {}} onLogout={() => {}} />);
  expect(await screen.findByText("Built it.")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Project name"), "notes");
  await userEvent.type(screen.getByLabelText("Your idea"), "A notes app with tags");
  await userEvent.click(screen.getByRole("button", { name: "Create and start" }));
  expect(create).toHaveBeenCalledWith("notes", "A notes app with tags", true, "vscode");
  await userEvent.type(screen.getByLabelText("Message to Claude about habit-tracker"), "Add dark mode");
  await userEvent.click(screen.getByRole("button", { name: "Send to Claude" }));
  expect(message).toHaveBeenCalledWith("s1", "Add dark mode");
});
