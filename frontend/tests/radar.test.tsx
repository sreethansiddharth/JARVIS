import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import Radar from "../src/pages/Radar";
import { setToken } from "../src/lib/api";

const base = {
  url: "https://arxiv.org/abs/1", source: "arXiv", published: "2026-10-31", created_at: "2026-11-01T08:00:00Z",
  effort: "small", risk: "low", suspicious: false, diffstat: null, report: null, error: null,
};
const items = [
  { ...base, id: "a".repeat(32), title: "MemAgent: memory for assistants", relevant: true, fit: 3, gist: "A memory paper.",
    for_jarvis: "Better recall.", brief: "Add memory decay.", status: "new" },
  { ...base, id: "b".repeat(32), title: "Protein folding", relevant: false, fit: 0, gist: "Biology.", for_jarvis: "n/a",
    brief: "", status: "new" },
  { ...base, id: "c".repeat(32), title: "Voice upgrade", relevant: true, fit: 2, gist: "Voice.", for_jarvis: "Faster.",
    brief: "Do it.", status: "ready", diffstat: " backend/x.py | 3 ++-", suspicious: true },
];

function serve() {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url);
      calls.push(`${init?.method ?? "GET"} ${u}`);
      const json = (v: unknown) => new Response(JSON.stringify(v), { status: 200 });
      if (u.endsWith("/api/radar/scan")) return json({ fetched: 200, added: 5, worth_it: 2 });
      if (u.includes("/propose")) return json({ ok: true, status: "awaiting_approval", action_id: "x" });
      if (u.includes("/api/radar")) return json({ scanning: false, last_scan: null, last_error: null, can_build: true, llm: true, items });
      return json({});
    }),
  );
  vi.stubGlobal("WebSocket", class { send() {} close() {} });
  return calls;
}

beforeEach(() => setToken("t"));
afterEach(() => vi.unstubAllGlobals());

it("shows gists worth building, hides the rest until asked, and proposes a build (never approves)", async () => {
  const calls = serve();
  render(<Radar />);
  expect(await screen.findByText("MemAgent: memory for assistants")).toBeInTheDocument();
  expect(screen.queryByText("Protein folding")).toBeNull();
  expect(screen.getByText(/looked like a prompt-injection attempt/)).toBeInTheDocument();
  expect(screen.getByText(/Ready: review the diff in Approvals/)).toBeInTheDocument();
  await userEvent.click(screen.getByLabelText(/Show everything/));
  expect(screen.getByText("Protein folding")).toBeInTheDocument();

  const card = screen.getByText("MemAgent: memory for assistants").closest("li")!;
  await userEvent.click(within(card).getByRole("button", { name: "Build into JARVIS" }));
  expect(await screen.findByText(/Card added to Approvals/)).toBeInTheDocument();
  expect(calls).toContain(`POST /api/radar/${"a".repeat(32)}/propose`);
  expect(calls.some((c) => c.includes("/api/approvals"))).toBe(false);

  await userEvent.click(screen.getByRole("button", { name: "Scan now" }));
  expect(await screen.findByText("Read 200 items: 5 new, 2 worth building.")).toBeInTheDocument();
});
