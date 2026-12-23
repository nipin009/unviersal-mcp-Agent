import { Activity, Check, Clock, Contrast, Folder, LayoutGrid, Layers, LogOut, MessageSquare, Monitor, Moon, MoreHorizontal, PanelLeft, Pencil, Plus, Search, Sun, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Thread, User } from "../api/types";
import { groupByDate } from "../lib/format";
import type { ThemePref } from "../lib/theme";
import { Logo } from "./shell/Logo";
import { IconButton, Menu, MenuContent, MenuItem, MenuLabel, MenuRadio, MenuSeparator, MenuTrigger, Skeleton, StatusDot, Tooltip, useConfirm, type Tone } from "./ui";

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
  width,
  onToggleCollapse,
  onOpenPalette,
}: {
  collapsed?: boolean;
  width?: number; // full width of the drawer when left out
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

  const dark = theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  const themeLabel = dark ? "Light mode" : "Dark mode";
  const flipTheme = () => onTheme(dark ? "light" : "dark");

  if (collapsed)
    return (
      <aside className="flex h-full w-[68px] shrink-0 flex-col items-center overflow-y-auto bg-side py-3.5" aria-label="Sidebar">
        <Logo size={30} className="mt-1.5 mb-2" />
        <RailItem icon={<PanelLeft size={20} />} label="Expand sidebar" shortcut="⌘B" onClick={() => onToggleCollapse?.()} />
        <button
          type="button"
          onClick={onNew}
          aria-label="New chat"
          title="New chat (⇧⌘O)"
          className="my-3 grid size-11 shrink-0 place-items-center rounded-xl bg-fg text-bg transition-opacity hover:opacity-85"
        >
          <Plus size={20} />
        </button>
        <RailItem icon={<Search size={20} />} label="Search" shortcut="⌘K" onClick={onOpenPalette} />
        <RailItem icon={<MessageSquare size={20} />} label="Recent chats" onClick={() => onToggleCollapse?.()} />
        <div className="min-h-4 flex-1" />
        {NAV.map(({ key, label, Icon }) => (
          <RailItem key={key} icon={<Icon size={20} />} label={label} active={current === key} onClick={() => onNav(key)} alert={key === "integrations" ? integrationsAlert : null} />
        ))}
        <RailItem icon={<Contrast size={20} />} label={themeLabel} onClick={flipTheme} />
      </aside>
    );

  return (
    <aside className="flex h-full shrink-0 flex-col bg-side px-3 pt-3.5 pb-3" style={{ width }} aria-label="Sidebar">
      <div className="mb-3 flex h-11 items-center gap-2.5 pl-2">
        <Logo size={30} />
        <span className="display-type flex-1 text-[23px] !font-semibold">Nexus</span>
        {onToggleCollapse && (
          <IconButton label="Collapse sidebar" shortcut="⌘B" side="bottom" size="lg" className="!text-fg hover:!bg-surface-1" onClick={onToggleCollapse}>
            <PanelLeft size={20} />
          </IconButton>
        )}
      </div>

      <button
        type="button"
        onClick={onNew}
        aria-label="New chat"
        title="New chat (⇧⌘O)"
        className="flex h-11 w-full shrink-0 items-center gap-3 rounded-xl bg-fg px-3 text-[16px] font-semibold text-bg transition-opacity hover:opacity-85"
      >
        <Plus size={20} aria-hidden /> New chat
      </button>
      <div className="group relative mt-1 shrink-0">
        <Search size={20} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-fg" aria-hidden />
        <input
          ref={searchRef}
          className="h-11 w-full rounded-xl border-[1.5px] border-transparent bg-transparent pr-9 pl-[42px] text-[16px] text-fg transition-colors outline-none placeholder:text-fg hover:bg-surface-1 focus:border-accent focus:bg-surface-1 focus:placeholder:text-fg-muted"
          placeholder="Search"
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
        {query && (
          <button type="button" className="absolute top-1/2 right-2.5 -translate-y-1/2 text-fg-muted hover:text-fg" onClick={() => setQuery("")} aria-label="Clear search">
            <X size={17} />
          </button>
        )}
      </div>

      <nav className="-mx-1 mt-3 min-h-0 flex-1 overflow-y-auto px-1 pb-2" aria-label="Conversations">
        {!loaded && (
          <div className="space-y-2.5 px-2 pt-2">
            {[70, 85, 60, 78, 50].map((w, i) => (
              <Skeleton key={i} className="h-4" style={{ width: `${w}%` }} />
            ))}
          </div>
        )}
        {loaded && threads.length === 0 && !query && (
          <p className="px-3 py-6 text-center text-[15px] text-fg-subtle">No conversations yet.</p>
        )}
        {found?.length === 0 && !searching && (
          <div className="px-3 py-6 text-center text-[15px] text-fg-subtle">
            <p>No conversations match.</p>
            <button type="button" className="mt-1 text-accent-fg hover:underline" onClick={() => setQuery("")}>
              Clear search
            </button>
          </div>
        )}
        {groups.map(([label, items]) => (
          <div key={label} className="mb-3">
            <div className="px-3 pt-1 pb-1.5 text-[14px] text-fg-muted">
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

      <nav className="shrink-0 pt-2" aria-label="Sections">
        {NAV.map(({ key, label, Icon }) => (
          <NavItem key={key} icon={<Icon size={20} aria-hidden />} label={label} active={current === key} onClick={() => onNav(key)}>
            {key === "integrations" && integrationsAlert && <StatusDot tone={integrationsAlert} />}
          </NavItem>
        ))}
        <NavItem icon={<Contrast size={20} aria-hidden />} label={themeLabel} active={false} onClick={flipTheme} />
      </nav>

      <div className="shrink-0">
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="flex h-11 w-full items-center gap-2.5 rounded-xl px-2 text-left transition-colors hover:bg-surface-1 data-[state=open]:bg-surface-1"
              aria-label="Account"
            >
              <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-surface-3 text-[15px] font-semibold text-fg">
                {(user.display_name || user.email).slice(0, 1).toUpperCase()}
              </span>
              <span className="min-w-0 flex-1 truncate text-[16px] text-fg">{user.display_name || user.email.split("@")[0]}</span>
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

const NAV = [
  { key: "integrations", label: "Integrations", Icon: LayoutGrid },
  { key: "schedules", label: "Schedules", Icon: Clock },
  { key: "files", label: "Files", Icon: Folder },
  { key: "activity", label: "Activity", Icon: Activity },
  { key: "memory", label: "Memory", Icon: Layers },
] as const;

function RailItem({ icon, label, shortcut, active = false, onClick, alert }: { icon: ReactNode; label: string; shortcut?: string; active?: boolean; onClick: () => void; alert?: Tone | null }) {
  return (
    <div className="relative">
      <IconButton label={label} shortcut={shortcut} side="right" size="lg" onClick={onClick} className={`!text-fg hover:!bg-surface-1 ${active ? "!bg-surface-1" : ""}`} aria-current={active ? "page" : undefined}>
        {icon}
      </IconButton>
      {alert && (
        <span className="pointer-events-none absolute top-2 right-2 flex">
          <StatusDot tone={alert} />
        </span>
      )}
    </div>
  );
}

function NavItem({ icon, label, active, onClick, children }: { icon: ReactNode; label: string; active: boolean; onClick: () => void; children?: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`flex h-11 w-full items-center gap-3 rounded-xl px-3 text-[16px] text-fg transition-colors hover:bg-surface-1 [@media(max-height:820px)]:h-9 ${active ? "bg-surface-1 font-semibold" : ""}`}
    >
      {icon}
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
        className="flex items-center gap-1 rounded-xl bg-surface-1 px-1.5 py-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          if (title.trim()) onRename(title.trim());
          setEditing(false);
        }}
      >
        <input
          className="h-8 min-w-0 flex-1 rounded-lg border border-border-strong bg-surface-1 px-2 text-[16px] outline-none focus:border-accent"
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
      className={`group relative flex h-11 items-center rounded-xl transition-colors [@media(max-height:820px)]:h-9 ${
        active ? "bg-surface-1 font-semibold" : "hover:bg-surface-1"
      }`}
    >
      <button
        type="button"
        className={`flex h-full min-w-0 flex-1 items-center gap-2 pr-1 pl-3 text-left text-[16px] text-fg ${unread ? "font-semibold" : ""}`}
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
          <span className="size-2 shrink-0 rounded-full bg-accent" role="img" aria-label="New result" title="New result" />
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
              className="mr-1 flex size-7 shrink-0 items-center justify-center rounded-lg text-fg-muted opacity-0 transition-opacity outline-none group-hover:opacity-100 hover:bg-surface-2 hover:text-fg focus-visible:opacity-100 data-[state=open]:opacity-100"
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
