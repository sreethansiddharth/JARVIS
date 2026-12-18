// WebSocket client with automatic reconnect (exponential backoff + jitter).
// The token is sent as the first message, never in the URL.

import type { AnswerReview, ToolCallInfo } from "./api";

export type WsEvent =
  | { type: "activity"; entry: { ts: string; type: string; message: string; data: Record<string, unknown> } }
  | { type: "approvals_changed" }
  | { type: "wake" } // the wake word was heard: may START listening, nothing more
  | { type: "claude"; session_id: string } // a Claude Code project changed (v1.8)
  | { type: "radar"; id?: string } // an AI Radar item or scan changed (v1.19)
  | { type: "chat"; role: "assistant"; id: string; content: string; origin: string; tool_calls?: ToolCallInfo[]; conversation_id?: string; review?: AnswerReview | null };

export const CLOSE_UNAUTHORIZED = 4401;
export const BACKOFF_BASE_MS = 1000;
export const BACKOFF_MAX_MS = 15000;

/** Delay before reconnect attempt number `attempt` (0-based). Deterministic when `jitter` is 0. */
export function nextDelay(attempt: number, jitter = 0): number {
  const exp = Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** attempt);
  return Math.round(exp + exp * jitter * 0.25);
}

export interface SocketLike {
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: string }) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  send(data: string): void;
  close(): void;
}

export interface ReconnectOptions {
  url: string;
  getToken: () => string | null;
  onEvent: (e: WsEvent) => void;
  onStatus: (connected: boolean) => void;
  /** The server closed the socket because the token was rejected (4401): stop retrying. */
  onAuthRejected?: () => void;
  createSocket?: (url: string) => SocketLike;
  random?: () => number;
}

export class ReconnectingSocket {
  private socket: SocketLike | null = null;
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stopped = false;
  private authed = false;
  private readonly opts: ReconnectOptions;

  constructor(opts: ReconnectOptions) {
    this.opts = opts;
  }

  start(): void {
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const s = this.socket;
    this.socket = null;
    if (s) {
      s.onclose = null;
      s.close();
    }
    this.opts.onStatus(false);
  }

  private connect(): void {
    if (this.stopped) return;
    const token = this.opts.getToken();
    if (!token) {
      this.opts.onStatus(false);
      return;
    }
    const make = this.opts.createSocket ?? ((u: string) => new WebSocket(u) as unknown as SocketLike);
    const s = make(this.opts.url);
    this.socket = s;
    this.authed = false;
    s.onopen = () => s.send(JSON.stringify({ type: "auth", token }));
    s.onmessage = (ev) => {
      let msg: { type?: string } & Record<string, unknown>;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "ready") {
        this.authed = true;
        this.attempt = 0;
        this.opts.onStatus(true);
        return;
      }
      if (this.authed) this.opts.onEvent(msg as unknown as WsEvent);
    };
    s.onerror = () => {
      /* onclose follows */
    };
    s.onclose = (ev) => {
      if (this.socket === s) this.socket = null;
      this.opts.onStatus(false);
      const code = (ev as { code?: number } | undefined)?.code;
      if (code === CLOSE_UNAUTHORIZED) {
        // Retrying with a rejected token would only feed the server's lockout counter.
        this.stopped = true;
        this.opts.onAuthRejected?.();
        return;
      }
      this.scheduleReconnect();
    };
  }

  private scheduleReconnect(): void {
    if (this.stopped || this.timer) return;
    const rnd = (this.opts.random ?? Math.random)();
    const delay = nextDelay(this.attempt, rnd);
    this.attempt += 1;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.connect();
    }, delay);
  }
}

export function wsUrl(): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/ws`;
}
