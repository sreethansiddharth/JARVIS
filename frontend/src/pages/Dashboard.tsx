import { useCallback, useEffect, useRef, useState } from "react";
import ActivityLog from "../components/ActivityLog";
import ApprovalPanel from "../components/ApprovalPanel";
import ChatList from "../components/ChatList";
import ChatPanel from "../components/ChatPanel";
import Avatar from "../components/Avatar";
import RadialMenu from "../components/RadialMenu";
import ClaudeQuestions from "../components/ClaudeQuestions";
import MemoryPanel from "../components/MemoryPanel";
import RemindersPanel from "../components/RemindersPanel";
import TasksPanel from "../components/TasksPanel";
import {
  api,
  getToken,
  type ActivityEntry,
  type Approval,
  type ChatMessage,
  type Conversation,
  type StatusInfo,
  type SystemStats,
  type ToolCallInfo,
  type AnswerReview,
  fetchSpeech,
} from "../lib/api";
import { claude, type ClaudeQuestion } from "../lib/claudeCode";
import { cancelSpeech, isSpeaking, isVoiceChatOpen, loadPrefs, onSpeaking, setNaturalSpeaker, speak } from "../lib/voice";
import { ReconnectingSocket, wsUrl, type WsEvent } from "../lib/ws";
import type { Page } from "../components/Sidebar";

type WsState = "connecting" | "up" | "down";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");

/** Server history plus anything that arrived meanwhile (e.g. a reply pushed over the WebSocket) and isn't in it yet. */
function mergeHistory(server: ChatMessage[], local: ChatMessage[]): ChatMessage[] {
  const ids = new Set(server.map((m) => m.id).filter(Boolean));
  const extra = local.filter((m) => m.id && m.id !== "briefing" && !ids.has(m.id) && !server.some((s) => s.content === m.content));
  return [...server, ...extra];
}

export default function Dashboard({
  view = "dashboard",
  onPending,
  onName,
  onNavigate,
}: {
  /** v1.19: which part of the workspace the sidebar opened */
  view?: Extract<Page, "dashboard" | "chat" | "memory">;
  /** how many things wait for the user (the sidebar badge) */
  onPending?: (n: number) => void;
  /** the user's name from the briefing (the sidebar footer) */
  onName?: (name: string) => void;
  /** v1.20: the radial quick-launch ring opens a section */
  onNavigate?: (p: Page) => void;
}) {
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
  const [memVersion, setMemVersion] = useState(0);
  const [remVersion, setRemVersion] = useState(0);
  const [wakeSignal, setWakeSignal] = useState(0);
  const [autoActive, setAutoActive] = useState(false);
  const [questions, setQuestions] = useState<ClaudeQuestion[]>([]);
  const [waitingOpen, setWaitingOpen] = useState(true);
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
  const pushAssistant = (content: string, id?: string | null, tool_calls?: ToolCallInfo[], cid = "main", review?: AnswerReview | null) => {
    if (cid !== activeRef.current) setIn(setUnread, cid, true);
    refreshConvs();
    editConv(cid, (m) => {
      const i = id ? m.findIndex((x) => x.id === id) : -1;
      if (i >= 0) {
        const next = [...m];
        next[i] = { ...next[i], tool_calls: tool_calls ?? next[i].tool_calls, review: review ?? next[i].review };
        return next;
      }
      return [...m, { id: id ?? undefined, role: "assistant", content, tool_calls, review }];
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
              pushAssistant(e.content, e.id, e.tool_calls, e.conversation_id ?? "main", e.review);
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
      pushAssistant(r.reply, r.reply_id, r.tool_calls, cid, r.review);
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

  // v1.19 tiles: this PC + the model and agents (polled while the overview is open)
  const [sys, setSys] = useState<SystemStats | null>(null);
  useEffect(() => {
    if (view !== "dashboard") return;
    let alive = true;
    const tick = () => api.system().then((s) => alive && setSys(s)).catch(() => alive && setSys(null));
    tick();
    const t = setInterval(tick, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [view]);
  useEffect(() => onPending?.(pending), [pending, onPending]);
  useEffect(() => {
    if (name) onName?.(name);
  }, [name, onName]);

  // Ctrl+K: jump to the command bar, like the mock-up says
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey && !e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        (document.querySelector('[aria-label="Message"]') as HTMLElement | null)?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // STOP AI: silence JARVIS and stop the brain at once (the brain is released on the Brain page)
  const stopAll = () => {
    cancelSpeech();
    api
      .brainKill(true)
      .then(() => setApprovalError("Stopped: JARVIS went quiet and the brain's kill switch is ON (release it on the Brain page)."))
      .catch(() => setApprovalError("JARVIS went quiet. The brain couldn't be reached; on the PC run scripts\\brain_kill.bat."))
      .finally(() => refreshApprovals());
  };

  const model = status?.gemini;
  const online = ws === "up" && !!model?.configured && model.reachable !== false;
  const coreState = ws === "down" ? "OFFLINE" : speaking ? "SPEAKING" : chatLoading ? "THINKING" : online ? "ONLINE" : "STANDBY";
  const hour = new Date().getHours();
  const part = hour >= 5 && hour < 12 ? "Good morning" : hour < 17 && hour >= 12 ? "Good afternoon" : hour < 22 && hour >= 17 ? "Good evening" : "Still up";
  const who = name ? name[0].toUpperCase() + name.slice(1) : "sir";
  const running = thinking.size + (sys?.agents ?? []).filter((a) => /running|scanning/.test(a.state)).length;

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

  const chatList = (
    <ChatList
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
    />
  );
  const chatPanel = (
    <ChatPanel
      userName={name}
      messages={messages}
      loading={chatLoading}
      error={chatError}
      onSend={send}
      wakeSignal={wakeSignal}
      onRate={(reply, rating, comment) => api.rateReply(activeId, reply, rating, comment)}
    />
  );
  const offline = ws === "down" && (
    <div role="alert" className="bg-danger/15 px-4 py-2 text-center text-sm font-medium text-danger">
      Connection lost - reconnecting...
    </div>
  );

  // ---------------- Chat: the full conversation view (several chats, voice) ----------------
  if (view === "chat") {
    return (
      <div className="flex h-full min-h-0 flex-col">
        {offline}
        <main className="flex min-h-0 flex-1 justify-center gap-4 px-3 pb-2 pt-3 md:px-6" aria-label="Conversation">
          <aside className="hidden w-64 shrink-0 flex-col md:flex">{chatList}</aside>
          {chatsOpen && (
            <div className="fixed inset-0 z-30 flex md:hidden" role="dialog" aria-label="Chats">
              <div className="flex w-72 max-w-[85%] flex-col border-r border-line bg-bg p-3">{chatList}</div>
              <button type="button" aria-label="Close chats" className="flex-1 bg-black/50" onClick={() => setChatsOpen(false)} />
            </div>
          )}
          <div className="flex min-h-0 w-full max-w-3xl flex-col">
            <div className="mb-2 flex items-center gap-2 md:hidden">
              <button type="button" onClick={() => setChatsOpen(true)} className="ui-chip min-h-10 px-3">
                Chats{unread.size ? ` (${unread.size})` : ""}
              </button>
              <span className="truncate text-sm text-muted">{convs.find((c) => c.id === activeId)?.title ?? "General"}</span>
              <button type="button" onClick={newChat} className="ui-chip ml-auto min-h-10 px-3">
                + New
              </button>
            </div>
            {pending > 0 && (
              <section aria-label="Waiting for you" className="mb-2 rounded-xl border border-warn/50 bg-panel">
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
            <div className="flex min-h-0 flex-1 flex-col">{chatPanel}</div>
          </div>
        </main>
      </div>
    );
  }

  // ---------------- Memory: notes and reminders ----------------
  if (view === "memory") {
    return (
      <div className="h-full overflow-y-auto px-4 py-6 md:px-8">
        <p className="ui-label">Workspace / Memory</p>
        <h1 className="ui-heading mt-2 text-3xl">Memory</h1>
        <p className="mt-1 text-sm text-muted">What JARVIS remembers about you, and your reminders. Every new note needs your approval.</p>
        <div className="mt-6 grid gap-4 lg:grid-cols-2">
          <div className="ui-card flex min-h-[24rem] flex-col p-4">
            <RemindersPanel version={remVersion} />
          </div>
          <div className="ui-card flex min-h-[24rem] flex-col p-4">
            <MemoryPanel version={memVersion} onChanged={() => setMemVersion((v) => v + 1)} />
          </div>
        </div>
      </div>
    );
  }

  // ---------------- Dashboard: the overview ----------------
  const tile = (label: string, value: string, sub: string) => (
    <div className="ui-card p-4">
      <p className="ui-label">{label}</p>
      <p className="ui-heading mt-3 text-2xl tabular-nums">{value}</p>
      <p className="ui-label mt-3">{sub}</p>
    </div>
  );
  const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v)}%`);
  const focus: [string, string][] = [
    ["Plan my day", "Plan my day: what's due, my reminders and anything waiting."],
    ["What's new in AI?", "Any new AI updates worth adding to JARVIS?"],
    ["Find my documents", "What study documents do I have?"],
  ];
  const recent = activity.slice(0, 6);

  return (
    <div className="flex min-h-full flex-col lg:h-full lg:min-h-0 lg:flex-row">
      <main className="min-w-0 flex-1 px-4 py-5 md:px-8 lg:min-h-0 lg:overflow-y-auto" aria-label="Overview">
        {offline}
        <div className="flex items-center justify-between gap-3">
          <p className="ui-label">Workspace / Overview</p>
          <p className={`ui-label ${online ? "text-accent" : "text-warn"}`}>{online ? "All systems online" : ws === "down" ? "Link lost" : "Linking"}</p>
        </div>
        <h1 className="ui-heading mt-3 text-3xl md:text-4xl">
          {part}, {who}.
        </h1>
        <p className="mt-1 text-sm text-muted">Your intelligence. Your workspace. One command away.</p>
        {pending > 0 && (
          <a href="#control" className="mt-3 inline-flex min-h-10 items-center rounded-lg border border-warn/50 px-3 text-sm text-warn lg:hidden">
            {pending} waiting for you - review
          </a>
        )}

        {/* the JARVIS core: the avatar on the left, the conversation and command bar on the right */}
        <section aria-label="JARVIS core" className="hud-frame mt-5 flex min-h-[26rem] flex-col p-4 md:h-[min(620px,72vh)] md:p-5">
          <div className="mb-3 flex items-center justify-between">
            <p className="ui-label text-accent">J.A.R.V.I.S / {coreState}</p>
            <p className="ui-label">01 core / 02 conversation</p>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-4 md:flex-row">
            <div className="flex shrink-0 items-center gap-4 md:w-52 md:flex-col md:justify-center">
              <Avatar
                state={ws === "down" ? "offline" : speaking ? "speaking" : chatLoading ? "thinking" : "idle"}
                className="h-44 md:h-auto md:max-h-[22rem] md:w-full"
              />
              <div className="space-y-1">
                <p className={`ui-heading text-xl tracking-[0.2em] ${speaking ? "text-accent" : "text-muted"}`}>
                  {speaking ? "SPEAKING" : chatLoading ? "THINKING" : ws === "down" ? "OFFLINE" : "LISTENING"}
                </p>
                <p className="ui-label">Voice / {loadPrefs().speakReplies ? "on" : "off"}</p>
                <p className="ui-label truncate">{sys?.model ?? model?.provider ?? "no model"}</p>
                <p className="ui-label">Chat {Math.max(1, convs.findIndex((c) => c.id === activeId) + 1)} / {Math.max(1, convs.length)}</p>
              </div>
            </div>
            <div className="hud-frame flex min-h-0 min-w-0 flex-1 flex-col p-3">
              <div className="mb-2 flex items-center gap-2">
                <select
                  value={activeId}
                  onChange={(e) => selectChat(e.target.value)}
                  aria-label="Chat"
                  className="min-h-9 min-w-0 flex-1 rounded-lg border border-line bg-bg px-2 text-sm"
                >
                  {(convs.length ? convs : [{ id: "main", title: "General" } as Conversation]).map((c) => (
                    <option key={c.id} value={c.id}>
                      {thinking.has(c.id) ? "… " : unread.has(c.id) ? "• " : ""}
                      {c.title}
                    </option>
                  ))}
                </select>
                <button type="button" onClick={newChat} className="ui-chip min-h-9 px-3">
                  + New
                </button>
              </div>
              {!messages.length && (
                <div className="px-1 pb-2">
                  <p className="ui-heading text-lg">{chatLoading ? "Thinking..." : "Ready when you are."}</p>
                  <p className="mt-1 text-sm text-muted">Type a command, tap the mic, or say "Hey JARVIS". Ctrl+K jumps here.</p>
                </div>
              )}
              <div className="flex min-h-0 flex-1 flex-col">{chatPanel}</div>
            </div>
          </div>
        </section>

        {/* this PC */}
        <section aria-label="System" className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
          {tile("CPU", pct(sys?.cpu), sys?.cpu == null ? "Not connected" : "This PC")}
          {tile("Memory", pct(sys?.memory), sys?.memory == null ? "Not connected" : "RAM in use")}
          {tile("GPU", sys?.gpu === "none" ? "None" : sys?.gpu ?? "—", sys ? "Hosted models" : "Not connected")}
          {tile("Network", sys?.network == null ? "—" : `${sys.network < 1024 ? sys.network.toFixed(0) + " KB/s" : (sys.network / 1024).toFixed(1) + " MB/s"}`, ws === "up" ? "Linked" : "Not connected")}
        </section>

        <section className="mt-4 grid gap-4 md:grid-cols-2">
          <div className="ui-card p-5">
            <h2 className="ui-heading text-lg">Your focus</h2>
            <p className="ui-label mt-2">Start with a clear intent</p>
            <ol className="mt-3 space-y-1">
              {focus.map(([label, text], i) => (
                <li key={label}>
                  <button
                    type="button"
                    onClick={() => send(text)}
                    disabled={chatLoading}
                    className="flex min-h-9 w-full items-center gap-3 rounded-lg px-2 text-left text-sm hover:bg-white/[0.03]"
                  >
                    <span className="font-mono text-xs text-muted">{String(i + 1).padStart(2, "0")}</span>
                    {label}
                  </button>
                </li>
              ))}
            </ol>
            <p className="ui-label mt-3">Suggested commands - tap to send</p>
          </div>
          <div className="ui-card p-5">
            <h2 className="ui-heading text-lg">Activity center</h2>
            <p className="mt-1 text-sm text-muted">A clear record of every action.</p>
            {recent.length === 0 ? (
              <p className="ui-heading mt-4">No executions yet</p>
            ) : (
              <ul className="mt-3 space-y-2" aria-label="Recent activity">
                {recent.map((e, i) => (
                  <li key={i} className="flex gap-3 text-sm">
                    <span className="shrink-0 font-mono text-xs text-muted">{new Date(e.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                    <span className="min-w-0 truncate">{e.message}</span>
                  </li>
                ))}
              </ul>
            )}
            <details className="mt-3">
              <summary className="ui-label cursor-pointer hover:text-ink">Full log and recent decisions</summary>
              <div className="mt-3 flex max-h-96 min-h-64 flex-col">
                <TasksPanel tasks={tasks} />
                <ActivityLog entries={activity} />
              </div>
            </details>
          </div>
        </section>
        <p className="ui-label mt-6 pb-2">JARVIS workspace v{status?.version ?? "…"} / least privilege by default</p>
      </main>

      {/* the system HUD (right) */}
      <aside aria-label="System HUD" className="shrink-0 space-y-5 border-t border-line bg-sidebar px-4 py-5 lg:w-80 lg:overflow-y-auto lg:border-l lg:border-t-0">
        <p className="ui-label">System HUD</p>
        <RadialMenu onNavigate={(p) => onNavigate?.(p)} active={speaking || chatLoading}>
          <span className="font-display text-2xl font-bold tracking-widest text-ink">J</span>
        </RadialMenu>
        <div className={`rounded-xl border p-4 ${online ? "border-accent/30 bg-accent/5" : "border-warn/40 bg-warn/5"}`}>
          <p className={`ui-label ${online ? "text-accent" : "text-warn"}`}>{online ? "Link established" : ws === "down" ? "Connection lost" : "Awaiting connection"}</p>
          <p className="mt-2 text-sm">
            {online
              ? pending > 0
                ? `Your workspace is ready. ${pending} ${pending === 1 ? "thing needs" : "things need"} your decision.`
                : "Your workspace is ready. Nothing is waiting for you."
              : !model?.configured
                ? "No AI model configured: set it in .env."
                : "Reconnecting to the JARVIS server..."}
          </p>
        </div>

        <div>
          <p className="ui-label">Intelligence</p>
          <p className="ui-heading mt-2 text-lg">{sys?.model ?? (model?.configured ? "Model connected" : "No model connected")}</p>
          <dl className="mt-2 space-y-1.5 text-xs">
            {(
              [
                ["Provider", sys?.provider ?? model?.provider ?? "Not configured"],
                ["Status", model?.reachable === false ? "Unreachable" : model?.configured ? "Reachable" : "—"],
                ["Uptime", status ? `${Math.floor(status.uptime_seconds / 3600)}h ${Math.floor((status.uptime_seconds % 3600) / 60)}m` : "—"],
              ] as [string, string][]
            ).map(([k, v]) => (
              <div key={k} className="flex justify-between gap-2">
                <dt className="ui-label">{k}</dt>
                <dd className="text-muted">{v}</dd>
              </div>
            ))}
          </dl>
        </div>

        <div className="border-t border-line pt-4">
          <p className="ui-label">Agent network</p>
          <ul className="mt-2 space-y-2.5">
            {(sys?.agents ?? []).map((a) => (
              <li key={a.name}>
                <p className="text-sm">{a.name}</p>
                <p className={`ui-label mt-0.5 ${/running|scanning|listening|on|ready/.test(a.state) ? "text-accent" : ""}`}>{a.state}</p>
              </li>
            ))}
            {!sys && <li className="ui-label">Standby / not connected</li>}
          </ul>
        </div>

        <section id="control" aria-label="You stay in control" className="scroll-mt-4 rounded-xl border border-line bg-panel p-4">
          <p className="text-sm text-accent">You stay in control.</p>
          <p className="mt-1 text-xs text-muted">
            Sensitive actions always require your confirmation.{pending > 0 ? ` ${pending} waiting:` : ""}
          </p>
          {pending > 0 || approvalError ? <div className="mt-3 max-h-[60vh] overflow-y-auto pr-1">{waitingBody}</div> : null}
        </section>

        <button
          type="button"
          onClick={stopAll}
          className="ui-label min-h-11 w-full rounded-lg border border-danger/40 bg-danger/10 !text-danger hover:bg-danger/20"
        >
          Stop AI
        </button>
        <p className="ui-label text-center">{running ? `${running} active execution${running > 1 ? "s" : ""}` : "No active executions"}</p>
      </aside>
    </div>
  );
}
