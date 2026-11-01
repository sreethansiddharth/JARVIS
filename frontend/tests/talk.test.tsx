import { render, screen } from "@testing-library/react";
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

it("opens as one conversation with what's waiting above it, the briefing and the check-in question", async () => {
  serve();
  render(<App />);
  expect(await screen.findByText("1 waiting for you")).toBeInTheDocument();
  expect(screen.getByText(/just say "approve"/)).toBeInTheDocument();
  expect(await screen.findByText("How did the DBMS quiz go?")).toBeInTheDocument();
  expect(screen.getByText(/Good evening, sir/)).toBeInTheDocument();
  expect(screen.getAllByLabelText("Message")).toHaveLength(1); // only ONE chat (and mic) exists
  expect(screen.getAllByRole("button", { name: "Approve" })).toHaveLength(1);
});

it("switches to the HUD and remembers it", async () => {
  serve();
  render(<App />);
  await screen.findByText("1 waiting for you");
  await userEvent.click(screen.getAllByRole("button", { name: "HUD view" })[0]);
  expect(screen.queryByText("1 waiting for you")).toBeNull();
  expect(screen.getByText("M-01 / Control")).toBeVisible();
  expect(screen.getAllByLabelText("Message")).toHaveLength(1);
  expect(localStorage.getItem("jarvis_layout")).toBe("hud");
});
