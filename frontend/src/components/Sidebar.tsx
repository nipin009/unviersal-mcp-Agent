import { Activity, CalendarClock, LogOut, MessageSquare, Network, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Thread, User } from "../api/types";
import { Button } from "./ui";

export function Sidebar({
  threads,
  activeId,
  user,
  onSelect,
  onNew,
  onRename,
  onDelete,
  onLogout,
  onOpenActivity,
  onOpenSchedules,
}: {
  threads: Thread[];
  activeId: string | null;
  user: User;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onLogout: () => void;
  onOpenActivity: () => void;
  onOpenSchedules: () => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Thread[] | null>(null);

  // Searches titles, messages and answers on the server (older conversations too).
  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setFound(null);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      api
        .threads(q)
        .then((ts) => live && setFound(ts))
        .catch(() => live && setFound([]));
    }, 250);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [query, threads]);
  const shown = found ?? threads;

  return (
    <aside className="flex h-full w-64 shrink-0 flex-col border-r border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex items-center gap-2 px-4 py-3">
        <div className="rounded-lg bg-indigo-600 p-1.5 text-white">
          <Network size={16} />
        </div>
        <span className="font-semibold">Nexus</span>
      </div>
      <div className="px-3 pb-2">
        <Button variant="primary" className="w-full" onClick={onNew}>
          <Plus size={15} /> New chat
        </Button>
      </div>
      <div className="relative px-3 pb-1">
        <Search size={13} className="pointer-events-none absolute left-5 top-1/2 -translate-y-1/2 text-zinc-400" />
        <input
          className="w-full rounded-lg border border-zinc-200 bg-transparent py-1 pl-7 pr-7 text-sm placeholder:text-zinc-400 dark:border-zinc-700"
          placeholder="Search conversations"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Escape" && setQuery("")}
          aria-label="Search conversations"
        />
        {query && (
          <button type="button" className="absolute right-5 top-1/2 -translate-y-1/2 text-zinc-400 hover:text-zinc-600" onClick={() => setQuery("")} aria-label="Clear search">
            <X size={13} />
          </button>
        )}
      </div>
      <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-1" aria-label="Conversations">
        {threads.length === 0 && !query && <p className="px-2 py-4 text-sm text-zinc-500">No conversations yet.</p>}
        {found?.length === 0 && <p className="px-2 py-4 text-sm text-zinc-500">No conversations match.</p>}
        {shown.map((t) => (
          <div
            key={t.id}
            className={`group flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm ${
              t.id === activeId
                ? "bg-zinc-100 font-medium dark:bg-zinc-800"
                : "text-zinc-700 hover:bg-zinc-50 dark:text-zinc-300 dark:hover:bg-zinc-800/50"
            }`}
          >
            {t.unread && t.id !== activeId ? (
              <span className="mx-[3px] h-2 w-2 shrink-0 rounded-full bg-blue-500" role="img" aria-label="New result" title="New result" />
            ) : (
              <MessageSquare size={14} className="shrink-0 text-zinc-400" />
            )}
            {editing === t.id ? (
              <input
                className="min-w-0 flex-1 rounded border border-zinc-300 bg-white px-1 text-sm dark:border-zinc-700 dark:bg-zinc-950"
                value={title}
                autoFocus
                onChange={(e) => setTitle(e.target.value)}
                onBlur={() => setEditing(null)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && title.trim()) {
                    onRename(t.id, title.trim());
                    setEditing(null);
                  }
                  if (e.key === "Escape") setEditing(null);
                }}
              />
            ) : (
              <button
                type="button"
                className={`min-w-0 flex-1 truncate text-left ${t.unread && t.id !== activeId ? "font-semibold text-zinc-900 dark:text-zinc-100" : ""}`}
                onClick={() => onSelect(t.id)}
              >
                {t.title}
              </button>
            )}
            <div className="hidden shrink-0 gap-0.5 group-hover:flex">
              <IconButton
                label="Rename"
                onClick={() => {
                  setEditing(t.id);
                  setTitle(t.title);
                }}
              >
                <Pencil size={13} />
              </IconButton>
              <IconButton
                label="Delete"
                onClick={() => {
                  if (confirm(`Delete "${t.title}"?`)) onDelete(t.id);
                }}
              >
                <Trash2 size={13} />
              </IconButton>
            </div>
          </div>
        ))}
      </nav>
      <div className="flex items-center gap-2 border-t border-zinc-200 px-3 py-2.5 text-sm dark:border-zinc-800">
        <div className="min-w-0 flex-1 truncate text-zinc-600 dark:text-zinc-400">{user.email}</div>
        <IconButton label="Scheduled tasks" onClick={onOpenSchedules}>
          <CalendarClock size={14} />
        </IconButton>
        <IconButton label="Activity" onClick={onOpenActivity}>
          <Activity size={14} />
        </IconButton>
        <IconButton label="Sign out" onClick={onLogout}>
          <LogOut size={14} />
        </IconButton>
      </div>
    </aside>
  );
}

function IconButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="rounded p-1 text-zinc-500 hover:bg-zinc-200 hover:text-zinc-800 dark:hover:bg-zinc-700 dark:hover:text-zinc-100"
    >
      {children}
    </button>
  );
}
