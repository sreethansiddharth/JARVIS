import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import MemoryPanel, { CONFIRM_WINDOW_MS } from "../src/components/MemoryPanel";
import type { Memory } from "../src/lib/api";
import { setToken } from "../src/lib/api";

const mem = (id: number, content: string, category: Memory["category"] = "fact"): Memory => ({
  id,
  created_at: "2026-01-02T10:00:00Z",
  category,
  content,
  source: "agent",
  active: true,
});

let db: Memory[];
let calls: { url: string; method: string }[];

function installFetch(opts: { failDelete?: boolean } = {}) {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ url, method });
      const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
      const u = new URL(url, "http://x");
      if (method === "DELETE") {
        if (opts.failDelete) return json({ detail: "There is no memory #1." }, 404);
        const id = Number(u.pathname.split("/").pop());
        db = db.filter((m) => m.id !== id);
        return json({ memory: { id, active: false } });
      }
      const q = u.searchParams.get("q")?.toLowerCase();
      return json({ memories: q ? db.filter((m) => m.content.toLowerCase().includes(q)) : db });
    }),
  );
}

beforeEach(() => {
  setToken("t");
  db = [mem(2, "My projects go in agent-workspace/projects", "project"), mem(1, "I like dark mode", "preference")];
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("MemoryPanel", () => {
  it("lists memories with category, id and content", async () => {
    installFetch();
    render(<MemoryPanel />);
    expect(await screen.findByText("My projects go in agent-workspace/projects")).toBeInTheDocument();
    expect(screen.getByText("I like dark mode")).toBeInTheDocument();
    expect(screen.getByText("project")).toBeInTheDocument();
    expect(screen.getByText("#2")).toBeInTheDocument();
  });

  it("shows an empty state", async () => {
    db = [];
    installFetch();
    render(<MemoryPanel />);
    expect(await screen.findByText(/Nothing remembered yet/)).toBeInTheDocument();
  });

  it("searches (debounced, server-side) and shows a no-match state", async () => {
    installFetch();
    render(<MemoryPanel />);
    await screen.findByText("I like dark mode");
    const box = screen.getByLabelText("Search memories");
    await userEvent.type(box, "dark");
    await waitFor(() => expect(screen.queryByText(/agent-workspace/)).toBeNull());
    expect(screen.getByText("I like dark mode")).toBeInTheDocument();
    const searchCalls = calls.filter((c) => c.url.includes("q="));
    expect(searchCalls.length).toBeLessThan(4); // debounced: not one request per keystroke
    expect(searchCalls.at(-1)?.url).toBe("/api/memories?q=dark");
    await userEvent.clear(box);
    await userEvent.type(box, "zzz");
    expect(await screen.findByText("No memories match.")).toBeInTheDocument();
    await userEvent.clear(box);
    expect(await screen.findByText(/agent-workspace/)).toBeInTheDocument();
  });

  it("needs a second click to forget, then removes the memory immediately", async () => {
    installFetch();
    const onChanged = vi.fn();
    render(<MemoryPanel onChanged={onChanged} />);
    await screen.findByText("I like dark mode");
    await userEvent.click(screen.getByLabelText("Forget memory 1"));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false); // first click only asks
    await userEvent.click(screen.getByRole("button", { name: "Confirm forget" }));
    await waitFor(() => expect(screen.queryByText("I like dark mode")).toBeNull());
    expect(calls.filter((c) => c.method === "DELETE").map((c) => c.url)).toEqual(["/api/memories/1"]);
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/agent-workspace/)).toBeInTheDocument(); // others untouched
  });

  it("drops the confirmation if you do not follow through", async () => {
    installFetch();
    render(<MemoryPanel />);
    await screen.findByText("I like dark mode");
    vi.useFakeTimers();
    fireEvent.click(screen.getByLabelText("Forget memory 1"));
    expect(screen.getByRole("button", { name: "Confirm forget" })).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(CONFIRM_WINDOW_MS + 10);
    });
    expect(screen.queryByRole("button", { name: "Confirm forget" })).toBeNull();
    expect(screen.getByLabelText("Forget memory 1")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  });

  it("shows the server's error and reloads when forgetting fails", async () => {
    installFetch({ failDelete: true });
    render(<MemoryPanel />);
    await screen.findByText("I like dark mode");
    await userEvent.click(screen.getByLabelText("Forget memory 1"));
    await userEvent.click(screen.getByRole("button", { name: "Confirm forget" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no memory #1.");
    expect(await screen.findByText("I like dark mode")).toBeInTheDocument();
  });

  it("reloads when the version prop changes (server-pushed memory change)", async () => {
    installFetch();
    const { rerender } = render(<MemoryPanel version={0} />);
    await screen.findByText("I like dark mode");
    db = [...db, mem(3, "Newly remembered note")];
    rerender(<MemoryPanel version={1} />);
    expect(await screen.findByText("Newly remembered note")).toBeInTheDocument();
  });
});
