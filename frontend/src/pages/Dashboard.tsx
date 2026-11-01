import { useCallback, useEffect, useRef, useState } from "react";
import ActivityLog from "../components/ActivityLog";
import ApprovalPanel from "../components/ApprovalPanel";
import ChatList from "../components/ChatList";
import ChatPanel from "../components/ChatPanel";
import ClaudeQuestions from "../components/ClaudeQuestions";
import { HudClock, HudModule, HudStat, ReactorMark, Telemetry } from "../components/Hud";
import MemoryPanel from "../components/MemoryPanel";
import RemindersPanel from "../components/RemindersPanel";
import StatusCard from "../components/StatusCard";
import TasksPanel from "../components/TasksPanel";
import {
  api,
  getToken,
  type ActivityEntry,
  type Approval,
  type ChatMessage,
  type Conversation,
  type StatusInfo,
  type ToolCallInfo,
  fetchSpeech,
} from "../lib/api";
import { claude, type ClaudeQuestion } from "../lib/claudeCode";
import { cancelSpeech, isSpeaking, isVoiceChatOpen, loadPrefs, onSpeaking, setNaturalSpeaker, speak } from "../lib/voice";
import { ReconnectingSocket, wsUrl, type WsEvent } from "../lib/ws";

type Tab = "chat" | "approvals" | "activity" | "memory";
type WsState = "connecting" | "up" | "down";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");

/** Server history plus anything that arrived meanwhile (e.g. a reply pushed over the WebSocket) and isn't in it yet. */
function mergeHistory(server: ChatMessage[], local: ChatMessage[]): ChatMessage[] {
  const ids = new Set(server.map((m) => m.id).filter(Boolean));
  const extra = local.filter((m) => m.id && m.id !== "briefing" && !ids.has(m.id) && !server.some((s) => s.content === m.content));
  return [...server, ...extra];
}

export default function Dashboard({
  onSettings,
  onProjects,
  onFactory,
  onCrew,
  onClaude,
  onBrain,
  onStudy,
  onLogout,
}: {
  onSettings: () => void;
  onProjects: () => void;
  onFactory?: () => void;
  onCrew?: () => void;
  onClaude?: () => void;
  onBrain?: () => void;
  onStudy?: () => void;
  onLogout: () => void;
}) {
  const [tab, setTab] = useState<Tab>("chat");
  const [menuOpen, setMenuOpen] = useState(false);
  // v1.15 multiple chats: messages, "thinking" and errors are kept per chat, so several can run at once.
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string>(() => {
    try {
      return localStorage.getItem("jarvis_chat") || "main";
    } catch {
      return "main";
    }
  });
  const activeRef = useRef(activeId);
  activeRef.current = activeId;
  const [byConv, setByConv] = useState<Record<string, ChatMessage[]>>({});
  const [thinking, setThinking] = useState<Set<string>>(new Set());
  const [unread, setUnread] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string | null>>({});
  const [chatsOpen, setChatsOpen] = useState(false); // phones: the chat list drawer
  const messages = byConv[activeId] ?? [];
  const chatLoading = thinking.has(activeId);
  const chatError = errors[activeId] ?? null;
  const editConv = (cid: string, fn: (m: ChatMessage[]) => ChatMessage[]) => setByConv((all) => ({ ...all, [cid]: fn(all[cid] ?? []) }));
  const setIn = (set: React.Dispatch<React.SetStateAction<Set<string>>>, cid: string, on: boolean) =>
    set((s) => {
      const n = new Set(s);
      if (on) n.add(cid);
      else n.delete(cid);
      return n;
    });
  const refreshConvs = useCallback(() => {
    api
      .conversations()
      .then((r) => mounted.current && setConvs(r.conversations ?? []))
      .catch(() => {
        /* transient */
      });
  }, []);
  const loadChat = useCallback((cid: string) => {
    api
      .history(cid)
      .then((r) => mounted.current && setByConv((all) => ({ ...all, [cid]: mergeHistory(r.messages ?? [], all[cid] ?? []) })))
      .catch(() => {
        if (cid !== "main") selectChat("main"); // it was deleted elsewhere
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const selectChat = (cid: string) => {
    setActiveId(cid);
    try {
      localStorage.setItem("jarvis_chat", cid);
    } catch {
      /* this visit only */
    }
    setIn(setUnread, cid, false);
    setChatsOpen(false);
    loadChat(cid);
  };
  const newChat = async () => {
    try {
      const r = await api.newConversation();
      setConvs((c) => [r.conversation, ...c]);
      setByConv((all) => ({ ...all, [r.conversation.id]: [] }));
      selectChat(r.conversation.id);
    } catch (e) {
      setErrors((x) => ({ ...x, [activeRef.current]: msg(e) }));
    }
  };
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [tasks, setTasks] = useState<Approval[]>([]);
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [approvalError, setApprovalError] = useState<string | null>(null);
  const [activity, setActivity] = useState<ActivityEntry[]>([]);
  const [status, setStatus] = useState<StatusInfo | null>(null);
  const [ws, setWs] = useState<WsState>("connecting");
  const [side, setSide] = useState<"activity" | "memory">("activity"); // desktop: bottom of the right column
  const [memVersion, setMemVersion] = useState(0);
  const [remVersion, setRemVersion] = useState(0);
  const [wakeSignal, setWakeSignal] = useState(0);
  const [autoActive, setAutoActive] = useState(false);
  const [questions, setQuestions] = useState<ClaudeQuestion[]>([]);
  // v1.14: "talk" (default) = one conversation with what's waiting shown above it; "hud" = the three-module layout.
  const [layout, setLayout] = useState<"talk" | "hud">(() => {
    try {
      return localStorage.getItem("jarvis_layout") === "hud" ? "hud" : "talk";
    } catch {
      return "talk";
    }
  });
  const [waitingOpen, setWaitingOpen] = useState(true);
  const switchLayout = () =>
    setLayout((l) => {
      const next = l === "talk" ? "hud" : "talk";
      try {
        localStorage.setItem("jarvis_layout", next);
      } catch {
        /* remembered for this visit only */
      }
      return next;
    });
  const [speaking, setSpeaking] = useState(false);
  const userName = useRef("");
  const [name, setName] = useState("");
  const pendingSeen = useRef<number | null>(null); // only a RISE in pending cards is announced
  const alertRef = useRef<(t: string) => void>(() => {});
  const lastAlert = useRef(0);
  useEffect(() => onSpeaking(setSpeaking), []);

  // Speak up when something new needs you, like a suit AI would (per device, Settings -> Voice; not during voice chat).
  const alert = (text: string) => {
    if (!loadPrefs().alerts || isVoiceChatOpen() || isSpeaking()) return;
    const now = Date.now();
    if (now - lastAlert.current < 4000) return; // one at a time, never a flood
    lastAlert.current = now;
    const lead = userName.current ? `${userName.current[0].toUpperCase()}${userName.current.slice(1)}, ` : "";
    speak(lead + text); // "Sir, Claude has a question for you."
  };
  alertRef.current = alert;
  const alertFor = (type: string, message: string) => {
    if (type === "claude_question") alert("Claude has a question for you.");
    else if (type === "claude_project_done") alert(message.replace("Claude Code finished", "Claude finished building").replace(/'/g, "") + ".");
    else if (type === "claude_project_failed") alert("Claude ran into a problem. Check the Claude page.");
    else if (type === "crew_list_finished") alert("your task list is done.");
    else if (type === "reminder_due") alert(message.replace(/^Reminder: /, "a reminder: ") + ".");
    else if (type === "brain_run_done") alert("my review is done. Its proposals are in Approvals.");
  };

  // v1.18: replies can use the server's natural voice (Settings -> Voice); the device voice is the fallback
  useEffect(() => {
    setNaturalSpeaker((t) => fetchSpeech(t));
    return () => setNaturalSpeaker(null);
  }, []);

  // Brain kill switch hotkey: Ctrl+Alt+K, anywhere in the dashboard. Stops it at once; release it on the Brain page.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        api
          .brainKill(true)
          .then(() => setApprovalError("Brain kill switch ON: the brain stopped and its open proposals were withdrawn."))
          .catch(() => setApprovalError("Could not reach JARVIS to stop the brain. On the PC run scripts\\brain_kill.bat."))
          .finally(() => refreshApprovals());
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The briefing: shown at the top of the chat, and spoken (after your first tap if the browser wants one).
  const briefed = useRef(false);
  const brief = (briefing: string, checkins: { id: string; text: string }[] = []) => {
    if (briefed.current) return;
    briefed.current = true;
    editConv(activeRef.current, (m) => [...m, { id: "briefing", role: "assistant", content: briefing }]);
    if (checkins.length && activeRef.current !== "main") selectChat("main"); // check-ins are asked in General
    checkins.forEach((c) => pushAssistant(c.text, c.id, undefined, "main")); // saved in chat, so your answer has context
    const text = [briefing, ...checkins.map((c) => c.text)].join(" ");
    if (!loadPrefs().briefing) return;
    const ua = (navigator as Navigator & { userActivation?: { hasBeenActive: boolean } }).userActivation;
    if (!ua || ua.hasBeenActive) {
      speak(text);
      return;
    }
    const once = () => {
      window.removeEventListener("pointerdown", once, true);
      if (!isVoiceChatOpen() && !isSpeaking()) speak(text);
    };
    window.addEventListener("pointerdown", once, true);
    setTimeout(() => window.removeEventListener("pointerdown", once, true), 120000);
  };
  const mounted = useRef(true);

  const refreshQuestions = useCallback(() => {
    claude
      .questions()
      .then((r) => mounted.current && setQuestions(r.questions ?? []))
      .catch(() => {
        /* transient; the next event refreshes */
      });
  }, []);
  const refreshApprovals = useCallback(async () => {
    try {
      const [p, d] = await Promise.all([api.approvals(), api.recentDecided()]);
      if (!mounted.current) return;
      const n = (p.approvals ?? []).length;
      if (pendingSeen.current !== null && n > pendingSeen.current) alertRef.current("an approval needs your tap.");
      pendingSeen.current = n;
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
    refreshQuestions();
    refreshStatus();
    refreshActivity();
    refreshAuto();
  }, [refreshApprovals, refreshQuestions, refreshStatus, refreshActivity, refreshAuto]);

  // The same reply can arrive twice (WebSocket push and HTTP response); the id makes it idempotent.
  const pushAssistant = (content: string, id?: string | null, tool_calls?: ToolCallInfo[], cid = "main") => {
    if (cid !== activeRef.current) setIn(setUnread, cid, true);
    refreshConvs();
    editConv(cid, (m) => {
      const i = id ? m.findIndex((x) => x.id === id) : -1;
      if (i >= 0) {
        const next = [...m];
        next[i] = { ...next[i], tool_calls: tool_calls ?? next[i].tool_calls };
        return next;
      }
      return [...m, { id: id ?? undefined, role: "assistant", content, tool_calls }];
    });
  };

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
        api
          .history(activeRef.current)
          .then((r) => {
            if (!mounted.current) return;
            setByConv((all) => ({ ...all, [activeRef.current]: r.messages ?? [] }));
            refreshConvs();
          })
          .catch(() => {
            if (activeRef.current !== "main") selectChat("main"); // the remembered chat was deleted
          })
          .then(() => Promise.all([api.briefing(), api.checkinsDue().catch(() => ({ asked: [] }))]))
          .then(([b, ci]) => {
            if (!mounted.current || !b || typeof b.text !== "string") return;
            userName.current = b.name ?? "";
            setName(b.name ?? "");
            brief(b.text, (ci?.asked ?? []).filter((c) => typeof c?.text === "string"));
          })
          .catch(() => {});
        refreshApprovals();
        refreshQuestions();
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
              if (e.entry.type.startsWith("reminder_")) setRemVersion((v) => v + 1);
              if (e.entry.type.startsWith("auto_approve")) refreshAuto();
              if (e.entry.type.startsWith("claude_")) refreshQuestions();
              if (e.entry.data?.tag !== "auto-approved") alertFor(e.entry.type, e.entry.message);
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
              pushAssistant(e.content, e.id, e.tool_calls, e.conversation_id ?? "main");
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
  }, [refreshAll, refreshApprovals, refreshQuestions, refreshStatus, refreshActivity, refreshAuto]);

  // Pending count in the browser tab title.
  const pending = approvals.length + questions.length;
  useEffect(() => {
    document.title = pending > 0 ? `(${pending}) JARVIS` : "JARVIS";
  }, [pending]);

  // Read a reply aloud, only if the user turned that on (default off) and only for replies this device asked for.
  const maybeSpeak = (text: string) => {
    if (loadPrefs().speakReplies) speak(text);
  };

  const send = async (text: string, input: "text" | "voice" | "conversation" = "text", heardWhileSpeaking = false): Promise<string | null> => {
    cancelSpeech();
    const cid = activeRef.current; // the reply belongs to THIS chat, even if you switch while it thinks
    setErrors((x) => ({ ...x, [cid]: null }));
    editConv(cid, (m) => [...m, { role: "user", content: text }]);
    setIn(setThinking, cid, true);
    try {
      const r = await api.chat(text, input, cid, heardWhileSpeaking);
      (r.cards ?? []).forEach((c) => pushAssistant(c.content, c.id, undefined, cid)); // e.g. a study answer + citation
      pushAssistant(r.reply, r.reply_id, r.tool_calls, cid);
      if (input !== "conversation") maybeSpeak(r.reply); // voice chat reads it itself, then listens again
      return r.reply;
    } catch (e) {
      setErrors((x) => ({ ...x, [cid]: msg(e) }));
      return null;
    } finally {
      setIn(setThinking, cid, false);
      refreshApprovals();
      refreshStatus();
    }
  };

  const withBusy = async (
    ids: string[],
    fn: () => Promise<{ assistant_reply: string | null; assistant_reply_id: string | null; assistant_conversation_id?: string | null }>,
  ) => {
    setApprovalError(null);
    setBusy((b) => new Set([...b, ...ids]));
    try {
      const r = await fn();
      if (r.assistant_reply) {
        pushAssistant(r.assistant_reply, r.assistant_reply_id, undefined, r.assistant_conversation_id ?? "main");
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

  const show = (t: Tab) => (tab === t ? "flex" : "hidden") + " md:flex";
  const model = status?.gemini;
  const provider = (model?.provider ?? "AI").toUpperCase();
  const modelTag = !model ? "LINKING" : !model.configured ? "NO MODEL" : model.reachable === false ? `${provider} DOWN` : `${provider} ONLINE`;
  const modelTone = !model ? "muted" : !model.configured || model.reachable === false ? "danger" : "ok";
  const waitingBody = (
    <>
      <ClaudeQuestions
        questions={questions}
        onAnswer={(id, a) =>
          claude
            .answer(id, a)
            .then(() => undefined)
            .catch((e) => setApprovalError(msg(e)))
            .finally(refreshQuestions)
        }
      />
      <ApprovalPanel
        approvals={approvals}
        busy={busy}
        error={approvalError}
        onApprove={(id, name, content) => withBusy([id], () => api.approve(id, name, content))}
        onReject={(id) => withBusy([id], () => api.reject(id))}
        onApproveBatch={(ids) => withBusy(ids, () => api.approveBatch(ids))}
        autoActive={autoActive}
        onPauseAuto={() => api.pauseAllAuto(true).then(refreshAuto).catch((e) => setApprovalError(msg(e)))}
      />
    </>
  );

  const memoryPanel = (
    <div className="flex min-h-0 flex-1 flex-col">
      <RemindersPanel version={remVersion} />
      <MemoryPanel version={memVersion} onChanged={() => setMemVersion((v) => v + 1)} />
    </div>
  );

  return (
    <div className="flex h-dvh flex-col">
      <header className="relative z-10 flex items-center justify-between gap-3 border-b border-accent/20 bg-bg/60 px-4 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] backdrop-blur-md">
        <div className="flex min-w-0 items-center gap-3">
          <ReactorMark size={34} active={speaking} />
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
                [layout === "talk" ? "HUD view" : "Talk view", switchLayout, "Switch between the conversation and the HUD"],
                ["Study", onStudy, "Study documents: ask your textbooks and slides"],
                ["Brain", onBrain, "The brain: observes, proposes, never acts"],
                ["Claude", onClaude, "Build a project with Claude Code"],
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

      {layout === "talk" && (
        <main className="flex min-h-0 flex-1 justify-center gap-4 px-3 pb-2 pt-2 md:px-6" aria-label="Conversation">
          {/* the chat list: a sidebar on wide screens, a drawer on phones */}
          <aside className="hidden w-64 shrink-0 flex-col md:flex"><ChatList
                conversations={convs}
                activeId={activeId}
                thinking={thinking}
                unread={unread}
                onSelect={selectChat}
                onNew={newChat}
                onRename={(id, title) => api.renameConversation(id, title).then(refreshConvs).catch(() => refreshConvs())}
                onDelete={(id) =>
                  api
                    .deleteConversation(id)
                    .then(() => {
                      if (id === activeRef.current) selectChat("main");
                      refreshConvs();
                    })
                    .catch((e) => setErrors((x) => ({ ...x, [activeRef.current]: msg(e) })))
                }
              /></aside>
          {chatsOpen && (
            <div className="fixed inset-0 z-30 flex md:hidden" role="dialog" aria-label="Chats">
              <div className="flex w-72 max-w-[85%] flex-col border-r border-line bg-bg p-3"><ChatList
                conversations={convs}
                activeId={activeId}
                thinking={thinking}
                unread={unread}
                onSelect={selectChat}
                onNew={newChat}
                onRename={(id, title) => api.renameConversation(id, title).then(refreshConvs).catch(() => refreshConvs())}
                onDelete={(id) =>
                  api
                    .deleteConversation(id)
                    .then(() => {
                      if (id === activeRef.current) selectChat("main");
                      refreshConvs();
                    })
                    .catch((e) => setErrors((x) => ({ ...x, [activeRef.current]: msg(e) })))
                }
              /></div>
              <button type="button" aria-label="Close chats" className="flex-1 bg-black/50" onClick={() => setChatsOpen(false)} />
            </div>
          )}
          <div className="flex min-h-0 w-full max-w-3xl flex-col">
            <div className="mb-2 flex items-center gap-2 md:hidden">
              <button type="button" onClick={() => setChatsOpen(true)} className="hud-chip min-h-10 px-3 text-sm">
                Chats{unread.size ? ` (${unread.size})` : ""}
              </button>
              <span className="truncate text-sm text-muted">{convs.find((c) => c.id === activeId)?.title ?? "General"}</span>
              <button type="button" onClick={newChat} className="hud-chip ml-auto min-h-10 px-3 text-sm">
                + New
              </button>
            </div>
            {pending > 0 && (
              <section aria-label="Waiting for you" className="mb-2 rounded-xl border border-warn/50 bg-panel/80">
                <button
                  type="button"
                  onClick={() => setWaitingOpen(!waitingOpen)}
                  aria-expanded={waitingOpen}
                  className="flex min-h-11 w-full items-center justify-between gap-2 px-3 text-left text-sm"
                >
                  <span>
                    <b className="text-warn">{pending} waiting for you</b>
                    <span className="ml-2 text-muted">tap, or just say "approve" / "reject"</span>
                  </span>
                  <span aria-hidden>{waitingOpen ? "▾" : "▸"}</span>
                </button>
                {waitingOpen && <div className="max-h-[45vh] overflow-y-auto px-3 pb-3">{waitingBody}</div>}
              </section>
            )}
            <div className="flex min-h-0 flex-1 flex-col">
              <ChatPanel userName={name} messages={messages} loading={chatLoading} error={chatError} onSend={send} wakeSignal={wakeSignal} onRate={(reply, rating, comment) => api.rateReply(activeId, reply, rating, comment)} />
            </div>
          </div>
        </main>
      )}

      <main className={`${layout === "talk" ? "hidden" : "grid"} hud-stage min-h-0 flex-1 grid-cols-[minmax(0,1fr)] gap-4 p-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)_minmax(0,1fr)] md:gap-5 md:p-5 xl:gap-8 xl:px-10 xl:py-6`}>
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
            <div className="min-h-0 flex-1 overflow-y-auto pr-1">{layout === "hud" && waitingBody}</div>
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
            {layout === "hud" && (
              <>
                <div className="mb-2 flex items-center gap-2">
                  <select
                    value={activeId}
                    onChange={(e) => selectChat(e.target.value)}
                    aria-label="Chat"
                    className="min-h-10 min-w-0 flex-1 rounded-lg border border-line bg-bg px-2 text-sm"
                  >
                    {convs.map((c) => (
                      <option key={c.id} value={c.id}>
                        {thinking.has(c.id) ? "… " : unread.has(c.id) ? "• " : ""}
                        {c.title}
                      </option>
                    ))}
                  </select>
                  <button type="button" onClick={newChat} className="hud-chip min-h-10 px-3 text-sm">
                    + New
                  </button>
                </div>
                <ChatPanel userName={name} messages={messages} loading={chatLoading} error={chatError} onSend={send} wakeSignal={wakeSignal} onRate={(reply, rating, comment) => api.rateReply(activeId, reply, rating, comment)} />
              </>
            )}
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
        hidden={layout === "talk"}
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
