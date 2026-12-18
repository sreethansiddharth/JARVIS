import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import App from "../src/App";
import { setToken } from "../src/lib/api";

const approval = {
  id: "a1", created_at: "2026-10-31T10:00:00Z", expires_at: "2026-11-01T10:00:00Z", tool: "create_folder", risk: "write",
  arguments: {}, summary: "Create folder `trip`", paths: [], preview: null, tier: 1, mode: "safe", project: null,
  status: "pending", result: null, requires_confirmation: false, confirm_target: null,
};

function serve() {
  const json = (v: unknown) => new Response(JSON.stringify(v), { status: 200 });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const u = String(url);
      if (u.includes("/api/status")) return json({ status: "ok", version: "1.14.0", pending_approvals: 1, gemini: { configured: true } });
      if (u.includes("/api/approvals?status=pending")) return json({ approvals: [approval] });
      if (u.includes("/api/approvals")) return json({ approvals: [] });
      if (u.includes("/api/briefing")) return json({ name: "sir", text: "Good evening, sir. Heads up: one approval waiting.", items: [] });
      if (u.includes("/api/checkins/due")) return json({ asked: [{ id: "c1", about: "DBMS quiz", text: "How did the DBMS quiz go?" }] });
      if (u.includes("/api/chat/history")) return json({ messages: [] });
      return json({});
    }),
  );
  vi.stubGlobal(
    "WebSocket",
    class {
      send() {}
      close() {}
    },
  );
}

beforeEach(() => {
  setToken("t");
  localStorage.removeItem("jarvis_layout");
});
afterEach(() => vi.unstubAllGlobals());

it("opens the workspace overview: core + command bar, what's waiting in the HUD, the briefing and the check-in", async () => {
  serve();
  render(<App />);
  expect(await screen.findByRole("region", { name: "JARVIS core" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/^Good (morning|afternoon|evening), Sir\.|^Still up, Sir\./);
  expect(await screen.findByText("How did the DBMS quiz go?")).toBeInTheDocument();
  expect(screen.getByText(/Good evening, sir/)).toBeInTheDocument();
  const control = screen.getByRole("region", { name: "You stay in control" });
  expect(await within(control).findByText(/Create folder/)).toBeInTheDocument();
  expect(screen.getAllByLabelText("Message")).toHaveLength(1); // only ONE chat (and mic) exists
  expect(screen.getAllByRole("button", { name: "Approve" })).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Stop AI" })).toBeInTheDocument();
  expect(screen.getByText("CPU")).toBeInTheDocument();
});

it("the sidebar opens the chat view (what's waiting above it) and memory", async () => {
  serve();
  render(<App />);
  await screen.findByRole("region", { name: "JARVIS core" });
  await userEvent.click(screen.getByRole("button", { name: "Chat" }));
  expect(await screen.findByText("1 waiting for you")).toBeInTheDocument();
  expect(screen.getByText(/just say "approve"/)).toBeInTheDocument();
  expect(screen.getAllByLabelText("Message")).toHaveLength(1);
  await userEvent.click(screen.getByRole("button", { name: "Memory" }));
  expect(await screen.findByRole("heading", { level: 1, name: "Memory" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /Dashboard/ }));
  expect(await screen.findByRole("region", { name: "JARVIS core" })).toBeInTheDocument();
});

it("Ctrl+K jumps to the command bar and Stop AI silences JARVIS and stops the brain", async () => {
  serve();
  render(<App />);
  await screen.findByRole("region", { name: "JARVIS core" });
  await userEvent.keyboard("{Control>}k{/Control}");
  expect(document.activeElement).toBe(screen.getByLabelText("Message"));
  await userEvent.click(screen.getByRole("button", { name: "Stop AI" }));
  const calls = (fetch as unknown as { mock: { calls: [string, RequestInit?][] } }).mock.calls;
  await waitFor(() => expect(calls.some(([u, init]) => String(u).includes("/api/brain/kill") && init?.body === JSON.stringify({ on: true }))).toBe(true));
});
