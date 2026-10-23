import { useCallback, useEffect, useRef, useState } from "react";
import ActivityLog from "../components/ActivityLog";
import ApprovalPanel from "../components/ApprovalPanel";
import ChatPanel from "../components/ChatPanel";
import { HudClock, HudModule, HudStat, ReactorMark, Telemetry } from "../components/Hud";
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

export default function Dashboard({
  onSettings,
  onProjects,
  onFactory,
  onCrew,
  onLogout,
}: {
  onSettings: () => void;
  onProjects: () => void;
  onFactory?: () => void;
  onCrew?: () => void;
  onLogout: () => void;
}) {
  const [tab, setTab] = useState<Tab>("chat");
  const [menuOpen, setMenuOpen] = useState(false);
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
              if (e.entry.type.startsWith("laptop_") || e.entry.type.startsWith("cloud_link_")) refreshStatus();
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
  const model = status?.gemini;
  const provider = (model?.provider ?? "AI").toUpperCase();
  const modelTag = !model ? "LINKING" : !model.configured ? "NO MODEL" : model.reachable === false ? `${provider} DOWN` : `${provider} ONLINE`;
  const modelTone = !model ? "muted" : !model.configured || model.reachable === false ? "danger" : "ok";
  const memoryPanel = <MemoryPanel version={memVersion} onChanged={() => setMemVersion((v) => v + 1)} />;

  return (
    <div className="flex h-dvh flex-col">
      <header className="relative z-10 flex items-center justify-between gap-3 border-b border-accent/20 bg-bg/60 px-4 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] backdrop-blur-md">
        <div className="flex min-w-0 items-center gap-3">
          <ReactorMark size={34} />
          <div className="min-w-0 leading-none">
            <h1 className="hud-title text-lg tracking-[0.35em] text-accent max-[459px]:sr-only">JARVIS</h1>
            <p className="hud-label mt-1 hidden text-[10px] sm:block">
              <span className={ws === "up" ? "text-ok" : ws === "down" ? "text-danger" : "text-warn"}>
                {ws === "up" ? "Link established" : ws === "down" ? "Link lost" : "Linking"}
              </span>
              {status?.version ? ` / v${status.version}` : ""}
            </p>
          </div>
          <span
            className={`h-2 w-2 shrink-0 rounded-full sm:hidden ${ws === "up" ? "bg-ok" : ws === "down" ? "bg-danger" : "bg-warn"}`}
            aria-hidden
          />
        </div>
        <div className="relative flex items-center gap-2 md:gap-3">
          {/* phones: the page buttons fold into one Menu so they never cover the logo */}
          <button
            type="button"
            onClick={() => setMenuOpen(!menuOpen)}
            aria-expanded={menuOpen}
            aria-controls="page-menu"
            className="hud-chip min-h-10 px-3 sm:hidden"
          >
            Menu
          </button>
          <div
            id="page-menu"
            className={`${menuOpen ? "flex" : "hidden"} absolute right-0 top-12 z-20 min-w-44 flex-col gap-2 rounded-lg border border-accent/30 bg-bg/95 p-2 shadow-lg sm:static sm:flex sm:min-w-0 sm:flex-row sm:border-0 sm:bg-transparent sm:p-0 sm:shadow-none md:gap-3`}
          >
            {(
              [
                ["Projects", onProjects, "Project Builder"],
                ["Crew", onCrew, "Task Crew: several tasks at once"],
                ["Agents", onFactory, "Agent Factory"],
                ["Settings", onSettings, "Settings"],
                ["Log out", onLogout, "Log out"],
              ] as [string, (() => void) | undefined, string][]
            )
              .filter(([, fn]) => fn)
              .map(([label, fn, title]) => (
                <button
                  key={label}
                  type="button"
                  title={title}
                  onClick={() => {
                    setMenuOpen(false);
                    fn!();
                  }}
                  className="hud-chip min-h-10 whitespace-nowrap px-3 text-left sm:px-3"
                >
                  {label}
                </button>
              ))}
          </div>
          <div className="hidden border-l border-accent/20 pl-3 lg:block">
            <HudClock />
          </div>
        </div>
      </header>

      {ws === "down" && (
        <div role="alert" className="bg-danger/15 px-4 py-2 text-center text-sm font-medium text-danger">
          Connection lost - reconnecting...
        </div>
      )}

      <main className="hud-stage grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] gap-4 p-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)_minmax(0,1fr)] md:gap-5 md:p-5 xl:gap-8 xl:px-10 xl:py-6">
        {/* M-01: approvals (left, tilted) */}
        <div className={`${show("approvals")} hud-tilt-left min-h-0 flex-col md:order-1`}>
          <HudModule
            code="M-01 / Control"
            title="Approvals"
            subtitle="Nothing changes until you approve it."
            tag={pending > 0 ? `${pending} pending` : "Clear"}
            tagTone={pending > 0 ? "warn" : "ok"}
            className="h-full"
          >
            <div className="mb-4 grid grid-cols-2 gap-3 border-b border-line pb-4">
              <HudStat label="Pending" value={pending} tone={pending > 0 ? "warn" : "muted"} />
              <HudStat label="Recently decided" value={tasks.length} tone="accent" />
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto pr-1">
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
          </HudModule>
        </div>

        {/* M-02: chat (centre, facing the user) */}
        <div className={`${show("chat")} hud-front min-h-0 flex-col md:order-2`}>
          <HudModule
            code="M-02 / Comms"
            title="Jarvis"
            subtitle="Ask anything. Drafts, files, projects, memory."
            tag={modelTag}
            tagTone={modelTone}
            className="h-full"
          >
            <ChatPanel messages={messages} loading={chatLoading} error={chatError} onSend={send} wakeSignal={wakeSignal} />
          </HudModule>
        </div>

        {/* M-03: system (right, tilted) */}
        <div className={`${show("activity")} hud-tilt-right min-h-0 flex-col md:order-3`}>
          <HudModule
            code="M-03 / System"
            title="Telemetry"
            subtitle="Status, recent tasks and the activity log."
            tag={ws === "up" ? "Live" : ws === "down" ? "Offline" : "Linking"}
            tagTone={ws === "up" ? "ok" : ws === "down" ? "danger" : "warn"}
            className="h-full"
          >
            <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-1 [&>*]:shrink-0">
              <StatusCard status={status} connected={ws === "up"} />
              <div className="rounded-md border border-line bg-panel/60 p-3">
                <Telemetry entries={activity} />
              </div>
              <TasksPanel tasks={tasks} />
              <div className="hidden gap-2 md:flex" role="group" aria-label="Right panel">
                {(["activity", "memory"] as const).map((v) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setSide(v)}
                    aria-pressed={side === v}
                    className={`hud-chip min-h-10 flex-1 ${side === v ? "border-accent bg-accent/15 text-accent" : "text-muted"}`}
                  >
                    {v}
                  </button>
                ))}
              </div>
              <div className={`flex min-h-[22rem] flex-1 flex-col ${side === "memory" ? "md:hidden" : ""}`}>
                <ActivityLog entries={activity} />
              </div>
              <div className={`hidden min-h-[22rem] flex-1 ${side === "memory" ? "md:flex md:flex-col" : ""}`}>{memoryPanel}</div>
            </div>
          </HudModule>
        </div>

        {/* phones: memory has its own tab */}
        <div className={`${tab === "memory" ? "flex" : "hidden"} min-h-0 flex-col md:hidden`}>
          <HudModule code="M-04 / Recall" title="Memory" subtitle="What JARVIS remembers about you." className="h-full">
            {memoryPanel}
          </HudModule>
        </div>
      </main>

      <nav
        className="grid grid-cols-4 border-t border-accent/20 bg-bg/80 pb-[env(safe-area-inset-bottom)] backdrop-blur-md md:hidden"
        aria-label="Sections"
      >
        {(["chat", "approvals", "activity", "memory"] as Tab[]).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            aria-current={tab === t ? "page" : undefined}
            className={`relative min-h-14 font-mono text-xs uppercase tracking-[0.18em] ${tab === t ? "hud-glow-text text-accent" : "text-muted"}`}
          >
            {t}
            {tab === t && <span className="absolute inset-x-6 top-0 h-0.5 bg-accent shadow-[0_0_8px_var(--color-accent)]" aria-hidden />}
            {t === "approvals" && pending > 0 && (
              <span
                aria-label={`${pending} pending`}
                className="absolute right-[18%] top-2 min-w-5 rounded-full bg-warn px-1.5 text-center font-sans text-xs font-bold tracking-normal text-bg"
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
