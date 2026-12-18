import {
  Activity,
  Blocks,
  Brain,
  CalendarClock,
  Check,
  FolderOpen,
  LogOut,
  Monitor,
  Moon,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Search,
  SquarePen,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Thread, User } from "../api/types";
import { groupByDate } from "../lib/format";
import type { ThemePref } from "../lib/theme";
import { Logo } from "./shell/Logo";
import { IconButton, Kbd, Menu, MenuContent, MenuItem, MenuLabel, MenuRadio, MenuSeparator, MenuTrigger, Skeleton, StatusDot, Tooltip, useConfirm, type Tone } from "./ui";

export type NavKey = "integrations" | "schedules" | "activity" | "memory" | "files";

export function Sidebar({
  threads,
  loaded,
  activeId,
  runningId,
  user,
  current,
  integrationsAlert,
  theme,
  onTheme,
  onSelect,
  onNew,
  onRename,
  onDelete,
  onLogout,
  onNav,
  collapsed = false,
  onToggleCollapse,
  onOpenPalette,
}: {
  collapsed?: boolean;
  onToggleCollapse?: () => void;
  onOpenPalette: () => void;
  threads: Thread[];
  loaded: boolean;
  activeId: string | null;
  runningId: string | null;
  user: User;
  current: NavKey | null;
  integrationsAlert: Tone | null;
  theme: ThemePref;
  onTheme: (t: ThemePref) => void;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onLogout: () => void;
  onNav: (k: NavKey) => void;
}) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Thread[] | null>(null);
  const [searching, setSearching] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);

  // Searches titles, messages and answers on the server (older conversations too).
  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setFound(null);
      setSearching(false);
      return;
    }
    let live = true;
    setSearching(true);
    const timer = setTimeout(() => {
      api
        .threads(q)
        .then((ts) => live && setFound(ts))
        .catch(() => live && setFound([]))
        .finally(() => live && setSearching(false));
    }, 250);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [query, threads]);

  // "/" focuses search, like many apps.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement;
      if (e.key === "/" && !e.metaKey && !e.ctrlKey && !/INPUT|TEXTAREA|SELECT/.test(t.tagName) && !t.isContentEditable) {
        e.preventDefault();
        searchRef.current?.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const groups = useMemo(() => (found ? (found.length ? [["Results", found] as const] : []) : groupByDate(threads)), [found, threads]);

  if (collapsed)
    return (
      <aside className="flex h-full w-[60px] shrink-0 flex-col items-center gap-1 border-r border-border bg-surface-1 py-3" aria-label="Sidebar">
        <div className="mb-2">
          <Logo size={24} />
        </div>
        <IconButton label="Expand sidebar" shortcut="⌘B" side="right" onClick={onToggleCollapse}>
          <PanelLeftOpen size={16} />
        </IconButton>
        <IconButton label="New chat" shortcut="⇧⌘O" side="right" onClick={onNew}>
          <SquarePen size={16} />
        </IconButton>
        <IconButton label="Search" shortcut="⌘K" side="right" onClick={onOpenPalette}>
          <Search size={16} />
        </IconButton>
        <div className="flex-1" />
        <RailItem icon={<Blocks size={16} />} label="Integrations" active={current === "integrations"} onClick={() => onNav("integrations")} alert={integrationsAlert} />
        <RailItem icon={<CalendarClock size={16} />} label="Scheduled tasks" active={current === "schedules"} onClick={() => onNav("schedules")} />
        <RailItem icon={<Activity size={16} />} label="Activity" active={current === "activity"} onClick={() => onNav("activity")} />
        <RailItem icon={<Brain size={16} />} label="Memory" active={current === "memory"} onClick={() => onNav("memory")} />
        <RailItem icon={<FolderOpen size={16} />} label="Files" active={current === "files"} onClick={() => onNav("files")} />
        <button
          type="button"
          onClick={onToggleCollapse}
          className="mt-2 flex size-8 items-center justify-center rounded-full bg-gradient-to-br from-accent to-violet text-[12px] font-semibold text-on-accent"
          aria-label="Expand sidebar"
          title={user.email}
        >
          {(user.display_name || user.email).slice(0, 1).toUpperCase()}
        </button>
      </aside>
    );

  return (
    <aside className="flex h-full w-[264px] shrink-0 flex-col border-r border-border bg-surface-1" aria-label="Sidebar">
      <div className="flex h-14 items-center gap-2.5 pr-2 pl-4">
        <Logo size={22} />
        <span className="flex-1 text-[15px] font-semibold tracking-[-0.01em]">Nexus</span>
        <IconButton label="Search and commands" shortcut="⌘K" side="bottom" size="sm" onClick={onOpenPalette}>
          <Search size={15} />
        </IconButton>
        {onToggleCollapse && (
          <IconButton label="Collapse sidebar" shortcut="⌘B" side="bottom" size="sm" onClick={onToggleCollapse}>
            <PanelLeftClose size={15} />
          </IconButton>
        )}
      </div>

      <div className="space-y-2 px-3 pb-3">
        <button
          type="button"
          onClick={onNew}
          aria-label="New chat"
          className="group flex h-9 w-full items-center gap-2 rounded-lg border border-border-strong bg-surface-1 px-3 text-[13px] font-medium text-fg shadow-[0_1px_2px_rgb(0_0_0/0.05)] transition-colors hover:bg-surface-2"
        >
          <SquarePen size={15} className="text-fg-muted group-hover:text-fg" />
          <span className="flex-1 text-left">New chat</span>
          <span className="opacity-0 transition-opacity group-hover:opacity-100">
            <Kbd>⇧⌘O</Kbd>
          </span>
        </button>
        <div className="relative">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-subtle" />
          <input
            ref={searchRef}
            className="h-8 w-full rounded-lg border border-transparent bg-surface-2 pr-8 pl-8 text-[13px] text-fg transition-colors outline-none placeholder:text-fg-subtle focus:border-border-strong focus:bg-surface-1"
            placeholder="Search conversations"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setQuery("");
                e.currentTarget.blur();
              }
            }}
            aria-label="Search conversations"
          />
          <span className="absolute top-1/2 right-2 -translate-y-1/2">
            {query ? (
              <button type="button" className="flex text-fg-subtle hover:text-fg" onClick={() => setQuery("")} aria-label="Clear search">
                <X size={14} />
              </button>
            ) : (
              <Kbd>/</Kbd>
            )}
          </span>
        </div>
      </div>

      <nav className="min-h-0 flex-1 overflow-y-auto px-2 pb-2" aria-label="Conversations">
        {!loaded && (
          <div className="space-y-2.5 px-2 pt-2">
            {[70, 85, 60, 78, 50].map((w, i) => (
              <Skeleton key={i} className="h-4" style={{ width: `${w}%` }} />
            ))}
          </div>
        )}
        {loaded && threads.length === 0 && !query && (
          <p className="px-3 py-6 text-center text-[13px] text-fg-subtle">No conversations yet.</p>
        )}
        {found?.length === 0 && !searching && (
          <div className="px-3 py-6 text-center text-[13px] text-fg-subtle">
            <p>No conversations match.</p>
            <button type="button" className="mt-1 text-accent-fg hover:underline" onClick={() => setQuery("")}>
              Clear search
            </button>
          </div>
        )}
        {groups.map(([label, items]) => (
          <div key={label} className="mb-3">
            <div className="sticky top-0 z-[1] bg-gradient-to-b from-surface-1 from-60% to-transparent px-2.5 pt-1 pb-1.5 text-[11px] font-medium text-fg-subtle">
              {label}
            </div>
            <div className="space-y-px">
              {items.map((t) => (
                <ThreadRow
                  key={t.id}
                  thread={t}
                  active={t.id === activeId}
                  running={t.id === runningId}
                  query={found ? query.trim() : ""}
                  onSelect={() => onSelect(t.id)}
                  onRename={(title) => onRename(t.id, title)}
                  onDelete={() => onDelete(t.id)}
                />
              ))}
            </div>
          </div>
        ))}
      </nav>

      <div className="space-y-px border-t border-border px-2 py-2">
        <NavItem icon={<Blocks size={15} />} label="Integrations" active={current === "integrations"} onClick={() => onNav("integrations")}>
          {integrationsAlert && <StatusDot tone={integrationsAlert} />}
        </NavItem>
        <NavItem icon={<CalendarClock size={15} />} label="Scheduled tasks" active={current === "schedules"} onClick={() => onNav("schedules")} />
        <NavItem icon={<Activity size={15} />} label="Activity" active={current === "activity"} onClick={() => onNav("activity")} />
        <NavItem icon={<Brain size={15} />} label="Memory" active={current === "memory"} onClick={() => onNav("memory")} />
        <NavItem icon={<FolderOpen size={15} />} label="Files" active={current === "files"} onClick={() => onNav("files")} />
      </div>

      <div className="border-t border-border p-2">
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors outline-none hover:bg-surface-2 data-[state=open]:bg-surface-2"
              aria-label="Account"
            >
              <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-accent to-violet text-[12px] font-semibold text-on-accent">
                {(user.display_name || user.email).slice(0, 1).toUpperCase()}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] font-medium text-fg">{user.display_name || user.email.split("@")[0]}</span>
                <span className="block truncate text-[11.5px] text-fg-subtle">{user.is_admin ? "Admin" : user.email}</span>
              </span>
              <MoreHorizontal size={15} className="text-fg-subtle" />
            </button>
          </MenuTrigger>
          <MenuContent side="top" align="start" className="w-60">
            <MenuLabel>{user.email}</MenuLabel>
            <MenuSeparator />
            <MenuLabel>Theme</MenuLabel>
            <MenuRadio
              value={theme}
              onChange={onTheme}
              options={[
                { value: "system", label: "System", icon: <Monitor size={14} /> },
                { value: "light", label: "Light", icon: <Sun size={14} /> },
                { value: "dark", label: "Dark", icon: <Moon size={14} /> },
              ]}
            />
            <MenuSeparator />
            <MenuItem icon={<LogOut size={14} />} onSelect={onLogout}>
              Sign out
            </MenuItem>
          </MenuContent>
        </Menu>
      </div>
    </aside>
  );
}

function RailItem({ icon, label, active, onClick, alert }: { icon: ReactNode; label: string; active: boolean; onClick: () => void; alert?: Tone | null }) {
  return (
    <div className="relative">
      <IconButton label={label} side="right" onClick={onClick} className={active ? "!bg-surface-2 !text-fg" : ""} aria-current={active ? "page" : undefined}>
        {icon}
      </IconButton>
      {alert && <StatusDot tone={alert} className="pointer-events-none absolute top-1 right-1" />}
    </div>
  );
}

function NavItem({ icon, label, active, onClick, children }: { icon: ReactNode; label: string; active: boolean; onClick: () => void; children?: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`flex h-8 w-full items-center gap-2.5 rounded-lg px-2.5 text-[13px] transition-colors ${
        active ? "bg-surface-2 font-medium text-fg" : "text-fg-muted hover:bg-surface-2 hover:text-fg"
      }`}
    >
      <span className={active ? "text-fg" : "text-fg-subtle"}>{icon}</span>
      <span className="flex-1 text-left">{label}</span>
      {children}
    </button>
  );
}

function ThreadRow({
  thread: t,
  active,
  running,
  query,
  onSelect,
  onRename,
  onDelete,
}: {
  thread: Thread;
  active: boolean;
  running: boolean;
  query: string;
  onSelect: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(t.title);
  const confirm = useConfirm();
  const unread = t.unread && !active;

  if (editing)
    return (
      <form
        className="flex items-center gap-1 rounded-lg bg-surface-2 px-1.5 py-1"
        onSubmit={(e) => {
          e.preventDefault();
          if (title.trim()) onRename(title.trim());
          setEditing(false);
        }}
      >
        <input
          className="h-6 min-w-0 flex-1 rounded-md border border-border-strong bg-surface-1 px-1.5 text-[13px] outline-none focus:border-accent"
          value={title}
          autoFocus
          onFocus={(e) => e.currentTarget.select()}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => setEditing(false)}
          onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
          aria-label="Conversation title"
        />
        <button type="submit" className="flex size-6 items-center justify-center rounded-md text-fg-muted hover:text-fg" aria-label="Save title" onMouseDown={(e) => e.preventDefault()}>
          <Check size={14} />
        </button>
      </form>
    );

  return (
    <div
      className={`group relative flex h-8 items-center rounded-lg transition-colors ${
        active ? "bg-surface-2 text-fg" : "text-fg-muted hover:bg-surface-2/70 hover:text-fg"
      }`}
    >
      {active && <span className="absolute top-1.5 bottom-1.5 left-0 w-[2px] rounded-full bg-accent" aria-hidden />}
      <button
        type="button"
        className={`flex h-full min-w-0 flex-1 items-center gap-2 pr-1 pl-2.5 text-left text-[13px] ${unread ? "font-semibold text-fg" : ""}`}
        onClick={onSelect}
        onDoubleClick={() => {
          setTitle(t.title);
          setEditing(true);
        }}
        aria-current={active ? "page" : undefined}
      >
        {running ? (
          <span className="flex size-2 shrink-0 items-center" title="Working" aria-label="Working">
            <StatusDot tone="accent" pulse />
          </span>
        ) : unread ? (
          <span className="size-2 shrink-0 rounded-full bg-info" role="img" aria-label="New result" title="New result" />
        ) : null}
        <span className="truncate">
          <Highlight text={t.title} query={query} />
        </span>
      </button>
      <Menu>
        <Tooltip content="More">
          <MenuTrigger asChild>
            <button
              type="button"
              className="mr-1 flex size-6 shrink-0 items-center justify-center rounded-md text-fg-subtle opacity-0 transition-opacity outline-none group-hover:opacity-100 hover:bg-surface-3 hover:text-fg focus-visible:opacity-100 data-[state=open]:opacity-100"
              aria-label="Conversation options"
            >
              <MoreHorizontal size={14} />
            </button>
          </MenuTrigger>
        </Tooltip>
        <MenuContent align="start" className="w-44">
          <MenuItem
            icon={<Pencil size={14} />}
            onSelect={() => {
              setTitle(t.title);
              setEditing(true);
            }}
          >
            Rename
          </MenuItem>
          <MenuItem
            danger
            icon={<Trash2 size={14} />}
            onSelect={async () => {
              if (await confirm({ title: "Delete conversation?", description: `"${t.title}" and its messages will be deleted.`, confirm: "Delete", danger: true }))
                onDelete();
            }}
          >
            Delete
          </MenuItem>
        </MenuContent>
      </Menu>
    </div>
  );
}

function Highlight({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const i = text.toLowerCase().indexOf(query.toLowerCase());
  if (i < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, i)}
      <mark className="rounded-[3px] bg-[var(--c-accent-soft-strong)] text-fg">{text.slice(i, i + query.length)}</mark>
      {text.slice(i + query.length)}
    </>
  );
}
