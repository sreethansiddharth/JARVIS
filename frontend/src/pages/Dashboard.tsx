import { useCallback, useEffect, useRef, useState } from "react";
import ActivityLog from "../components/ActivityLog";
import ApprovalPanel from "../components/ApprovalPanel";
import ChatPanel from "../components/ChatPanel";
import MemoryPanel from "../components/MemoryPanel";
import StatusCard from "../components/StatusCard";
import TasksPanel from "../components/TasksPanel";
import {
  api,
  getToken,
  type ActivityEntry,
  type Approval,
  type ChatMessage,
  type StatusInfo,
  type ToolCallInfo,
} from "../lib/api";
import { cancelSpeech, loadPrefs, speak } from "../lib/voice";
import { ReconnectingSocket, wsUrl, type WsEvent } from "../lib/ws";

type Tab = "chat" | "approvals" | "activity" | "memory";
type WsState = "connecting" | "up" | "down";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");

export default function Dashboard({ onSettings, onProjects, onLogout }: { onSettings: () => void; onProjects: () => void; onLogout: () => void }) {
  const [tab, setTab] = useState<Tab>("chat");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [tasks, setTasks] = useState<Approval[]>([]);
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [approvalError, setApprovalError] = useState<string | null>(null);
  const [activity, setActivity] = useState<ActivityEntry[]>([]);
  const [status, setStatus] = useState<StatusInfo | null>(null);
  const [ws, setWs] = useState<WsState>("connecting");
  const [side, setSide] = useState<"activity" | "memory">("activity"); // desktop: bottom of the right column
  const [memVersion, setMemVersion] = useState(0);
  const [wakeSignal, setWakeSignal] = useState(0);
  const [autoActive, setAutoActive] = useState(false);
  const mounted = useRef(true);

  const refreshApprovals = useCallback(async () => {
    try {
      const [p, d] = await Promise.all([api.approvals(), api.recentDecided()]);
      if (!mounted.current) return;
      setApprovals(p.approvals ?? []);
      setTasks((d.approvals ?? []).filter((a) => a.status !== "pending"));
    } catch {
      /* transient; the next event or reconnect refreshes */
    }
  }, []);
  const refreshAuto = useCallback(() => {
    api
      .projects()
      .then((r) => mounted.current && setAutoActive(!r.auto_paused_everywhere && r.projects.some((p) => p.auto_approve && !p.auto_paused)))
      .catch(() => {});
  }, []);
  const refreshStatus = useCallback(() => {
    api.status().then((s) => mounted.current && setStatus(s)).catch(() => mounted.current && setStatus(null));
  }, []);
  const refreshActivity = useCallback(() => {
    api.activity().then((r) => mounted.current && setActivity(r.entries ?? [])).catch(() => {});
  }, []);
  const refreshAll = useCallback(() => {
    refreshApprovals();
    refreshStatus();
    refreshActivity();
    refreshAuto();
  }, [refreshApprovals, refreshStatus, refreshActivity, refreshAuto]);

  // The same reply can arrive twice (WebSocket push and HTTP response); the id makes it idempotent.
  const pushAssistant = (content: string, id?: string | null, tool_calls?: ToolCallInfo[]) =>
    setMessages((m) => {
      const i = id ? m.findIndex((x) => x.id === id) : -1;
      if (i >= 0) {
        const next = [...m];
        next[i] = { ...next[i], tool_calls: tool_calls ?? next[i].tool_calls };
        return next;
      }
      return [...m, { id: id ?? undefined, role: "assistant", content, tool_calls }];
    });

  useEffect(() => {
    mounted.current = true;
    let poll: ReturnType<typeof setInterval> | undefined;
    let socket: ReconnectingSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;

    // Check the token with ONE request first. A stale token would otherwise fire many parallel requests that all
    // fail, which the server counts toward its failed-login lockout.
    const boot = () =>
      api
      .status()
      .then((st) => {
        if (!mounted.current) return;
        setStatus(st);
        api.history().then((r) => mounted.current && setMessages(r.messages ?? [])).catch(() => {});
        refreshApprovals();
        refreshActivity();
        refreshAuto();
        poll = setInterval(() => {
          refreshStatus();
          refreshAuto();
        }, 30000);

        socket = new ReconnectingSocket({
          url: wsUrl(),
          getToken,
          onStatus: (up) => {
            if (!mounted.current) return;
            setWs(up ? "up" : "down");
            if (up) refreshAll(); // catch up on anything missed while offline
          },
          onAuthRejected: () => window.dispatchEvent(new Event("jarvis:unauthorized")),
          onEvent: (e: WsEvent) => {
            if (!mounted.current) return;
            if (e.type === "activity") {
              setActivity((a) => [e.entry, ...a].slice(0, 500));
              if (e.entry.type.startsWith("memory_")) setMemVersion((v) => v + 1);
              if (e.entry.type.startsWith("auto_approve")) refreshAuto();
              if (e.entry.type.startsWith("action_")) {
                refreshApprovals();
                refreshStatus();
              }
            } else if (e.type === "approvals_changed") {
              refreshApprovals();
              refreshStatus();
            } else if (e.type === "wake") {
              setWakeSignal((n) => n + 1); // only ever starts a listening session
            } else if (e.type === "chat") {
              pushAssistant(e.content, e.id, e.tool_calls);
            }
          },
        });
        socket.start();
      })
      .catch((e) => {
        // 401 already triggered logout. Anything else (server down): show offline and retry the whole startup.
        if (!mounted.current || (e as { status?: number })?.status === 401) return;
        setWs("down");
        retry = setTimeout(boot, 3000);
      });
    boot();

    return () => {
      mounted.current = false;
      if (poll) clearInterval(poll);
      if (retry) clearTimeout(retry);
      socket?.stop();
    };
  }, [refreshAll, refreshApprovals, refreshStatus, refreshActivity, refreshAuto]);

  // Pending count in the browser tab title.
  useEffect(() => {
    document.title = approvals.length > 0 ? `(${approvals.length}) JARVIS` : "JARVIS";
  }, [approvals.length]);

  // Read a reply aloud, only if the user turned that on (default off) and only for replies this device asked for.
  const maybeSpeak = (text: string) => {
    if (loadPrefs().speakReplies) speak(text);
  };

  const send = async (text: string, input: "text" | "voice" = "text") => {
    cancelSpeech();
    setChatError(null);
    setMessages((m) => [...m, { role: "user", content: text }]);
    setChatLoading(true);
    try {
      const r = await api.chat(text, input);
      pushAssistant(r.reply, r.reply_id, r.tool_calls);
      maybeSpeak(r.reply);
    } catch (e) {
      setChatError(msg(e));
    } finally {
      setChatLoading(false);
      refreshApprovals();
      refreshStatus();
    }
  };

  const withBusy = async (
    ids: string[],
    fn: () => Promise<{ assistant_reply: string | null; assistant_reply_id: string | null }>,
  ) => {
    setApprovalError(null);
    setBusy((b) => new Set([...b, ...ids]));
    try {
      const r = await fn();
      if (r.assistant_reply) {
        pushAssistant(r.assistant_reply, r.assistant_reply_id);
        maybeSpeak(r.assistant_reply);
      }
    } catch (e) {
      setApprovalError(msg(e));
    } finally {
      setBusy((b) => {
        const n = new Set(b);
        ids.forEach((i) => n.delete(i));
        return n;
      });
      refreshApprovals();
      refreshStatus();
    }
  };

  const pending = approvals.length;
  const show = (t: Tab) => (tab === t ? "flex" : "hidden") + " md:flex";

  return (
    <div className="flex h-dvh flex-col">
      <header className="flex items-center justify-between border-b border-line bg-panel px-4 py-2 pt-[max(0.5rem,env(safe-area-inset-top))]">
        <div className="flex items-center gap-2">
          <span className={`h-2.5 w-2.5 rounded-full ${ws === "up" ? "bg-ok" : ws === "down" ? "bg-danger" : "bg-warn"}`} aria-hidden />
          <h1 className="text-base font-bold tracking-[0.25em] text-accent">JARVIS</h1>
        </div>
        <div className="flex gap-2">
          <button type="button" onClick={onProjects} className="min-h-10 rounded-lg border border-line px-3 text-sm">
            Projects
          </button>
          <button type="button" onClick={onSettings} className="min-h-10 rounded-lg border border-line px-3 text-sm">
            Settings
          </button>
          <button type="button" onClick={onLogout} className="min-h-10 rounded-lg border border-line px-3 text-sm">
            Log out
          </button>
        </div>
      </header>

      {ws === "down" && (
        <div role="alert" className="bg-danger/15 px-4 py-2 text-center text-sm font-medium text-danger">
          Connection lost - reconnecting...
        </div>
      )}

      <main className="grid min-h-0 flex-1 gap-4 p-4 md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)]">
        <div className={`${show("chat")} min-h-0 flex-col`}>
          <ChatPanel messages={messages} loading={chatLoading} error={chatError} onSend={send} wakeSignal={wakeSignal} />
        </div>
        <div className={`${show("approvals")} min-h-0 flex-col overflow-y-auto`}>
          <ApprovalPanel
            approvals={approvals}
            busy={busy}
            error={approvalError}
            onApprove={(id, name) => withBusy([id], () => api.approve(id, name))}
            onReject={(id) => withBusy([id], () => api.reject(id))}
            onApproveBatch={(ids) => withBusy(ids, () => api.approveBatch(ids))}
            autoActive={autoActive}
            onPauseAuto={() => api.pauseAllAuto(true).then(refreshAuto).catch((e) => setApprovalError(msg(e)))}
          />
        </div>
        <div className={`${show("activity")} min-h-0 flex-col gap-4`}>
          <StatusCard status={status} connected={ws === "up"} />
          <TasksPanel tasks={tasks} />
          <div className="hidden gap-2 md:flex" role="group" aria-label="Right panel">
            {(["activity", "memory"] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setSide(v)}
                aria-pressed={side === v}
                className={`min-h-10 flex-1 rounded-lg border text-sm font-semibold capitalize ${
                  side === v ? "border-accent bg-accent/15 text-accent" : "border-line text-muted"
                }`}
              >
                {v}
              </button>
            ))}
          </div>
          <div className={`min-h-0 flex-1 ${side === "memory" ? "md:hidden" : ""}`}>
            <ActivityLog entries={activity} />
          </div>
          <div className={`hidden min-h-0 flex-1 ${side === "memory" ? "md:block" : ""}`}>
            <MemoryPanel version={memVersion} onChanged={() => setMemVersion((v) => v + 1)} />
          </div>
        </div>
        <div className={`${tab === "memory" ? "flex" : "hidden"} min-h-0 flex-col md:hidden`}>
          <MemoryPanel version={memVersion} onChanged={() => setMemVersion((v) => v + 1)} />
        </div>
      </main>

      <nav
        className="grid grid-cols-4 border-t border-line bg-panel pb-[env(safe-area-inset-bottom)] md:hidden"
        aria-label="Sections"
      >
        {(["chat", "approvals", "activity", "memory"] as Tab[]).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            aria-current={tab === t ? "page" : undefined}
            className={`relative min-h-14 text-sm font-semibold capitalize ${tab === t ? "text-accent" : "text-muted"}`}
          >
            {t}
            {t === "approvals" && pending > 0 && (
              <span
                aria-label={`${pending} pending`}
                className="absolute right-[22%] top-2 min-w-5 rounded-full bg-warn px-1.5 text-center text-xs font-bold text-bg"
              >
                {pending}
              </span>
            )}
          </button>
        ))}
      </nav>
    </div>
  );
}
