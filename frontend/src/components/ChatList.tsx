import { useState } from "react";
import type { Conversation } from "../lib/api";

interface Props {
  conversations: Conversation[];
  activeId: string;
  /** Chats with an answer still coming (they keep working while you're in another chat). */
  thinking: Set<string>;
  /** Chats with a new reply you haven't looked at. */
  unread: Set<string>;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
}

/** v1.15: the list of chats, like ChatGPT/Claude. */
export default function ChatList({ conversations, activeId, thinking, unread, onSelect, onNew, onRename, onDelete }: Props) {
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  return (
    <nav aria-label="Chats" className="flex min-h-0 flex-1 flex-col gap-2">
      <button type="button" onClick={onNew} className="min-h-11 rounded-lg border border-accent/50 bg-accent/10 px-3 text-left text-sm font-semibold text-accent">
        + New chat
      </button>
      <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto">
        {conversations.map((c) => {
          const active = c.id === activeId;
          return (
            <li key={c.id}>
              {editing === c.id ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (draft.trim()) onRename(c.id, draft.trim());
                    setEditing(null);
                  }}
                >
                  <input
                    autoFocus
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onBlur={() => setEditing(null)}
                    aria-label="Chat name"
                    maxLength={120}
                    className="min-h-10 w-full rounded-lg border border-accent bg-bg px-2 text-sm text-ink"
                  />
                </form>
              ) : (
                <div className={`group flex items-center gap-1 rounded-lg ${active ? "bg-accent/15" : "hover:bg-panel-2"}`}>
                  <button
                    type="button"
                    onClick={() => onSelect(c.id)}
                    aria-current={active ? "page" : undefined}
                    className="min-h-11 min-w-0 flex-1 px-2 py-1 text-left"
                  >
                    <span className={`flex items-center gap-1.5 truncate text-sm ${active ? "font-semibold text-ink" : "text-ink/90"}`}>
                      {thinking.has(c.id) && <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-accent" aria-label="thinking" />}
                      {!thinking.has(c.id) && unread.has(c.id) && <span className="h-2 w-2 shrink-0 rounded-full bg-warn" aria-label="new reply" />}
                      <span className="truncate">{c.title}</span>
                    </span>
                    {c.last_message && <span className="block truncate text-xs text-muted">{c.last_message}</span>}
                  </button>
                  <button
                    type="button"
                    title="Rename"
                    aria-label={`Rename ${c.title}`}
                    onClick={() => {
                      setDraft(c.title);
                      setEditing(c.id);
                    }}
                    className="min-h-9 shrink-0 px-1.5 text-xs text-muted opacity-70 hover:text-ink sm:opacity-0 sm:group-hover:opacity-100"
                  >
                    ✎
                  </button>
                  {c.id !== "main" && (
                    <button
                      type="button"
                      title="Delete"
                      aria-label={`Delete ${c.title}`}
                      onClick={() => window.confirm(`Delete the chat "${c.title}"?`) && onDelete(c.id)}
                      className="min-h-9 shrink-0 px-1.5 text-xs text-muted opacity-70 hover:text-danger sm:opacity-0 sm:group-hover:opacity-100"
                    >
                      ✕
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
