import { vi } from "vitest";
import { BACKOFF_MAX_MS, nextDelay, ReconnectingSocket, type SocketLike, type WsEvent } from "../src/lib/ws";

class FakeSocket implements SocketLike {
  onopen: ((ev: unknown) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev: unknown) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  sent: string[] = [];
  closed = false;
  send(d: string) {
    this.sent.push(d);
  }
  close() {
    this.closed = true;
  }
  // test helpers
  open() {
    this.onopen?.({});
  }
  serverSays(obj: unknown) {
    this.onmessage?.({ data: JSON.stringify(obj) });
  }
  drop(code?: number) {
    this.onclose?.({ code });
  }
}

function setup(token: string | null = "tok") {
  const sockets: FakeSocket[] = [];
  const events: WsEvent[] = [];
  const statuses: boolean[] = [];
  const ws = new ReconnectingSocket({
    url: "ws://x/ws",
    getToken: () => token,
    onEvent: (e) => events.push(e),
    onStatus: (s) => statuses.push(s),
    createSocket: () => {
      const s = new FakeSocket();
      sockets.push(s);
      return s;
    },
    random: () => 0,
  });
  return { ws, sockets, events, statuses };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("nextDelay", () => {
  it("doubles from 1s and caps", () => {
    expect([0, 1, 2, 3].map((a) => nextDelay(a))).toEqual([1000, 2000, 4000, 8000]);
    expect(nextDelay(10)).toBe(BACKOFF_MAX_MS);
    expect(nextDelay(0, 1)).toBe(1250); // jitter adds up to 25%
  });
});

describe("ReconnectingSocket", () => {
  it("authenticates by message (not in the URL) and reports connected only after 'ready'", () => {
    const { ws, sockets, statuses } = setup();
    ws.start();
    sockets[0].open();
    expect(JSON.parse(sockets[0].sent[0])).toEqual({ type: "auth", token: "tok" });
    expect(statuses).toEqual([]);
    sockets[0].serverSays({ type: "ready" });
    expect(statuses).toEqual([true]);
  });

  it("ignores events that arrive before authentication completes", () => {
    const { ws, sockets, events } = setup();
    ws.start();
    sockets[0].open();
    sockets[0].serverSays({ type: "approvals_changed" });
    expect(events).toEqual([]);
    sockets[0].serverSays({ type: "ready" });
    sockets[0].serverSays({ type: "approvals_changed" });
    expect(events).toEqual([{ type: "approvals_changed" }]);
  });

  it("reconnects automatically with growing backoff, and resets after success", () => {
    const { ws, sockets, statuses } = setup();
    ws.start();
    sockets[0].open();
    sockets[0].serverSays({ type: "ready" });
    sockets[0].drop();
    expect(statuses).toEqual([true, false]);
    expect(sockets).toHaveLength(1);

    vi.advanceTimersByTime(999);
    expect(sockets).toHaveLength(1);
    vi.advanceTimersByTime(1); // 1s after the first drop
    expect(sockets).toHaveLength(2);

    sockets[1].drop(); // fails to connect: next wait is 2s
    vi.advanceTimersByTime(1999);
    expect(sockets).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(3);

    sockets[2].open();
    sockets[2].serverSays({ type: "ready" }); // success resets the backoff
    sockets[2].drop();
    vi.advanceTimersByTime(1000);
    expect(sockets).toHaveLength(4);
    expect(statuses.at(-1)).toBe(false);
  });

  it("stop() cancels pending reconnects and closes the socket", () => {
    const { ws, sockets } = setup();
    ws.start();
    sockets[0].drop();
    ws.stop();
    vi.advanceTimersByTime(60000);
    expect(sockets).toHaveLength(1);

    const b = setup();
    b.ws.start();
    b.ws.stop();
    expect(b.sockets[0].closed).toBe(true);
  });

  it("stops retrying when the server rejects the token (4401) and reports it", () => {
    const sockets: FakeSocket[] = [];
    const rejected = vi.fn();
    const ws = new ReconnectingSocket({
      url: "ws://x/ws",
      getToken: () => "stale",
      onEvent: () => {},
      onStatus: () => {},
      onAuthRejected: rejected,
      createSocket: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });
    ws.start();
    sockets[0].open();
    sockets[0].drop(4401);
    vi.advanceTimersByTime(120000);
    expect(sockets).toHaveLength(1); // no reconnect storm that would feed the lockout counter
    expect(rejected).toHaveBeenCalledTimes(1);
  });

  it("keeps retrying after other close codes, e.g. lockout (4429) or a normal drop", () => {
    const { ws, sockets } = setup();
    ws.start();
    sockets[0].drop(4429);
    vi.advanceTimersByTime(1000);
    expect(sockets).toHaveLength(2);
    sockets[1].drop(1006);
    vi.advanceTimersByTime(2000);
    expect(sockets).toHaveLength(3);
  });

  it("does not connect without a token", () => {
    const { ws, sockets, statuses } = setup(null);
    ws.start();
    expect(sockets).toHaveLength(0);
    expect(statuses).toEqual([false]);
  });

  it("ignores malformed frames", () => {
    const { ws, sockets, events } = setup();
    ws.start();
    sockets[0].open();
    sockets[0].serverSays({ type: "ready" });
    sockets[0].onmessage?.({ data: "not json" });
    expect(events).toEqual([]);
  });
});
