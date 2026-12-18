import { useState, type ReactNode } from "react";

export type Page =
  | "dashboard"
  | "chat"
  | "memory"
  | "projects"
  | "study"
  | "radar"
  | "claude"
  | "factory"
  | "crew"
  | "brain"
  | "settings";

const I = (d: string) => (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

// [page, label, icon, what it is]
const ITEMS: [Page, string, ReactNode, string][] = [
  ["dashboard", "Dashboard", I("M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z"), "Overview"],
  ["chat", "Chat", I("M4 5h16v11H8l-4 4z"), "Conversations, several at once"],
  ["memory", "Memory", I("M12 3a7 7 0 0 0-4 12.7V19h8v-3.3A7 7 0 0 0 12 3zM9 21h6"), "What JARVIS remembers, and your reminders"],
  ["projects", "Projects", I("M3 7h6l2 2h10v10H3z"), "Project Builder"],
  ["study", "Study", I("M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM4 19V5"), "Ask your textbooks and slides"],
  ["radar", "AI Radar", I("M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 12l6-6M12 12m-4 0a4 4 0 1 0 8 0"), "New AI research, news and patents"],
  ["claude", "Coding", I("M8 8l-4 4 4 4M16 8l4 4-4 4"), "Build projects with Claude Code"],
  ["factory", "Agents", I("M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"), "Agent Factory"],
  ["crew", "Workflows", I("M6 6m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0M18 18m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0M8 6h5a3 3 0 0 1 3 3v7"), "Task Crew: several tasks at once"],
  ["brain", "Brain", I("M12 4v16M8 6a3 3 0 0 0-3 3v1a3 3 0 0 0 0 6 3 3 0 0 0 3 3M16 6a3 3 0 0 1 3 3v1a3 3 0 0 1 0 6 3 3 0 0 1-3 3"), "Observes, proposes, never acts"],
  ["settings", "Settings", I("M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12l2-1-1-3-2 .3-1.5-1.5L17 5l-3-1-1 2h-2L10 4 7 5l.5 2.8L6 9.3 4 9l-1 3 2 1v2l-2 1 1 3 2-.3 1.5 1.5L7 21l3 1 1-2h2l1 2 3-1-.5-2.8 1.5-1.5 2 .3 1-3-2-1z"), "Settings"],
];

export function Brand() {
  return (
    <div className="flex items-center gap-2">
      <span className="font-display text-2xl font-semibold tracking-[0.2em] text-accent">JARVIS</span>
    </div>
  );
}

export default function Sidebar({
  page,
  onNavigate,
  onLogout,
  owner = "",
  badges = {},
}: {
  page: Page;
  onNavigate: (p: Page) => void;
  onLogout: () => void;
  owner?: string;
  badges?: Partial<Record<Page, number>>;
}) {
  const [open, setOpen] = useState(false); // phones: the drawer
  const go = (p: Page) => {
    setOpen(false);
    onNavigate(p);
  };
  const nav = (
    <nav aria-label="Sections" className="flex flex-col gap-0.5">
      {ITEMS.map(([p, label, icon, title]) => (
        <button
          key={p}
          type="button"
          title={title}
          onClick={() => go(p)}
          aria-current={page === p ? "page" : undefined}
          className={`flex min-h-10 items-center gap-3 rounded-lg border px-3 text-left text-[13px] transition-colors ${
            page === p ? "border-accent/40 bg-accent/10 text-accent" : "border-transparent text-muted hover:bg-white/[0.03] hover:text-ink"
          }`}
        >
          {icon}
          <span className="flex-1">{label}</span>
          {!!badges[p] && (
            <span className="min-w-5 rounded-full bg-warn px-1.5 text-center text-[11px] font-bold text-bg">{badges[p]}</span>
          )}
        </button>
      ))}
    </nav>
  );
  const footer = (
    <div className="mt-auto space-y-2 pt-6">
      <p className="ui-label truncate">{(owner || "you").toUpperCase()} / PERSONAL</p>
      <button type="button" onClick={onLogout} className="ui-label hover:text-ink">
        Log out
      </button>
    </div>
  );
  return (
    <>
      {/* wide screens: a fixed rail */}
      <aside className="hidden w-56 shrink-0 flex-col border-r border-line bg-sidebar px-3 py-5 lg:flex">
        <div className="mb-1 px-2">
          <Brand />
          <p className="ui-label mt-2">Personal operating system</p>
        </div>
        <div className="mt-6">{nav}</div>
        <div className="px-2">{footer}</div>
      </aside>
      {/* phones and tablets: a top bar with a drawer */}
      <div className="flex items-center justify-between border-b border-line bg-sidebar px-4 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] lg:hidden">
        <Brand />
        <button type="button" onClick={() => setOpen(true)} aria-label="Open menu" className="ui-chip min-h-10 px-3">
          Menu{Object.values(badges).some(Boolean) ? " •" : ""}
        </button>
      </div>
      {open && (
        <div className="fixed inset-0 z-40 flex lg:hidden" role="dialog" aria-label="Menu">
          <div className="flex w-64 max-w-[85%] flex-col overflow-y-auto border-r border-line bg-sidebar px-3 py-4">
            <div className="mb-4 px-2">
              <Brand />
            </div>
            {nav}
            <div className="px-2">{footer}</div>
          </div>
          <button type="button" aria-label="Close menu" className="flex-1 bg-black/60" onClick={() => setOpen(false)} />
        </div>
      )}
    </>
  );
}
