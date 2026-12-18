import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import App from "../src/App";
import { setToken } from "../src/lib/api";

type Pending = { resolve: (v: Response) => void; body: { message: string; conversation_id: string } };

function serve() {
  const json = (v: unknown) => new Response(JSON.stringify(v), { status: 200 });
  const convs = [
    { id: "main", title: "General", created_at: "", updated_at: "", last_message: "", messages: 0, busy: false },
    { id: "quiz01", title: "DBMS quiz prep", created_at: "", updated_at: "", last_message: "normal forms...", messages: 2, busy: false },
  ];
  const chats: Pending[] = [];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const u = String(url);
    if (u.includes("/api/status")) return json({ status: "ok", version: "1.15.0", pending_approvals: 0, gemini: { configured: true } });
    if (u.includes("/api/approvals")) return json({ approvals: [] });
    if (u.includes("/api/briefing")) return json({ name: "sir", text: "Good evening, sir.", items: [] });
    if (u.includes("/api/checkins/due")) return json({ asked: [] });
    if (u.includes("/api/conversations") && init?.method === "POST")
      return json({ conversation: { id: "new001", title: "New chat", created_at: "", updated_at: "", last_message: "", messages: 0, busy: false } });
    if (u.includes("/api/conversations")) return json({ conversations: convs });
    if (u.includes("conversation_id=quiz01")) return json({ messages: [{ role: "user", content: "explain 3NF" }, { role: "assistant", content: "normal forms..." }] });
    if (u.includes("/api/chat/history")) return json({ messages: [] });
    if (u.endsWith("/api/chat")) {
      const body = JSON.parse(String(init?.body));
      return new Promise<Response>((resolve) => chats.push({ resolve, body }));
    }
    return json({});
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal(
    "WebSocket",
    class {
      send() {}
      close() {}
    },
  );
  return { chats, json };
}

beforeEach(() => {
  setToken("t");
  localStorage.removeItem("jarvis_layout");
  localStorage.removeItem("jarvis_chat");
});
afterEach(() => vi.unstubAllGlobals());

it("lists chats, switches, and keeps two chats thinking at the same time", async () => {
  const { chats, json } = serve();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Chat" })); // the sidebar's Chat section
  const sidebar = (await screen.findAllByRole("navigation", { name: "Chats" }))[0];
  expect(await within(sidebar).findByText("DBMS quiz prep")).toBeInTheDocument();

  // ask something in General...
  await userEvent.type(screen.getByLabelText("Message"), "plan my week{enter}");
  expect(chats[0].body).toMatchObject({ message: "plan my week", conversation_id: "main" });
  // ...switch to the quiz chat while General is still thinking, and ask there too
  await userEvent.click(within(sidebar).getByText("DBMS quiz prep"));
  expect(await screen.findByText("explain 3NF")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Message"), "quiz me{enter}");
  expect(chats[1].body).toMatchObject({ message: "quiz me", conversation_id: "quiz01" });
  expect(chats).toHaveLength(2); // both are running at once

  // General's answer arrives while you're in the quiz chat: it goes to General, marked unread
  await act(async () => chats[0].resolve(json({ reply: "Here's your week.", reply_id: "r1", tool_calls: [], hit_limit: false })));
  expect(screen.queryByText("Here's your week.")).toBeNull();
  await waitFor(() => expect(within(sidebar).getByLabelText("new reply")).toBeInTheDocument());
  await act(async () => chats[1].resolve(json({ reply: "Q1: what is 2NF?", reply_id: "r2", tool_calls: [], hit_limit: false })));
  expect(await screen.findByText("Q1: what is 2NF?")).toBeInTheDocument();

  await userEvent.click(within(sidebar).getByText("General"));
  expect(await screen.findByText("Here's your week.")).toBeInTheDocument();
  expect(localStorage.getItem("jarvis_chat")).toBe("main");
});

it("starts a new chat", async () => {
  serve();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Chat" })); // the sidebar's Chat section
  const sidebar = (await screen.findAllByRole("navigation", { name: "Chats" }))[0];
  await userEvent.click(within(sidebar).getByRole("button", { name: "+ New chat" }));
  await waitFor(() => expect(localStorage.getItem("jarvis_chat")).toBe("new001"));
});
