import { Activity, Check, Clock, Contrast, Folder, LayoutGrid, Layers, LogOut, MessageSquare, Monitor, Moon, MoreHorizontal, PanelLeft, Pencil, Plus, Search, Sun, Trash2, UserPen, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import { isVisitor, type Thread, type User } from "../api/types";
import { groupByDate } from "../lib/format";
import type { ThemePref } from "../lib/theme";
import { Avatar } from "./Avatar";
import { HugoFace } from "./shell/HugoFace";
import { IconButton, Menu, MenuContent, MenuItem, MenuLabel, MenuRadio, MenuSeparator, MenuTrigger, Skeleton, StatusDot, Tooltip, useConfirm, type Tone } from "./ui";

export type NavKey = "integrations" | "schedules" | "activity" | "memory" | "files" | "profile";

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
  onHome,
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
  onHome: () => void;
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
      <aside className="flex h-full w-[54px] shrink-0 flex-col items-center overflow-y-auto border-r border-border bg-side py-2.5" aria-label="Sidebar">
        <button type="button" onClick={onHome} aria-label="Home" title="Home" className="mt-1.5 mb-2 transition-transform duration-200 ease-out hover:scale-110">
          <HugoFace size={26} alive />
        </button>
        <RailItem icon={<PanelLeft size={16} />} label="Expand sidebar" shortcut="⌘B" onClick={() => onToggleCollapse?.()} />
        <button
          type="button"
          onClick={onNew}
          aria-label="New chat"
          title="New chat (⇧⌘O)"
          className="my-3 grid size-8 shrink-0 place-items-center rounded-lg bg-fg text-bg transition-opacity hover:opacity-85"
        >
          <Plus size={16} />
        </button>
        <RailItem icon={<Search size={16} />} label="Search" shortcut="⌘K" onClick={onOpenPalette} />
        <RailItem icon={<MessageSquare size={16} />} label="Recent chats" onClick={() => onToggleCollapse?.()} />
        <div className="min-h-4 flex-1" />
        {NAV.map(({ key, label, Icon }) => (
          <RailItem key={key} icon={<Icon size={16} />} label={label} active={current === key} onClick={() => onNav(key)} alert={key === "integrations" ? integrationsAlert : null} />
        ))}
        <RailItem icon={<Contrast size={16} />} label={themeLabel} onClick={flipTheme} />
        <RailItem icon={<Avatar user={user} size={20} />} label="Profile" active={current === "profile"} onClick={() => onNav("profile")} />
      </aside>
    );

  return (
    <aside className="flex h-full shrink-0 flex-col border-r border-border bg-side px-2.5 pt-2.5 pb-2.5" style={{ width }} aria-label="Sidebar">
      <div className="mb-3 flex h-9 items-center gap-2.5 pl-2">
        <button type="button" onClick={onHome} aria-label="Home" className="group flex flex-1 items-center gap-2.5 text-left">
          <HugoFace size={26} alive className="transition-transform duration-200 ease-out group-hover:-rotate-6" />
          <span className="display-type text-[19px] !font-semibold">Hugo</span>
        </button>
        {onToggleCollapse && (
          <IconButton label="Collapse sidebar" shortcut="⌘B" side="bottom" size="lg" className="!text-fg hover:!bg-surface-1" onClick={onToggleCollapse}>
            <PanelLeft size={16} />
          </IconButton>
        )}
      </div>

      <button
        type="button"
        onClick={onNew}
        aria-label="New chat"
        title="New chat (⇧⌘O)"
        className="flex h-8 w-full shrink-0 items-center gap-2.5 rounded-lg bg-fg px-2.5 text-[13px] font-medium text-bg transition-opacity hover:opacity-85"
      >
        <Plus size={16} aria-hidden /> New chat
      </button>
      <div className="group relative mt-1 shrink-0">
        <Search size={16} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-muted" aria-hidden />
        <input
          ref={searchRef}
          className="h-8 w-full rounded-lg border border-transparent bg-transparent pr-8 pl-[35px] text-[13px] text-fg transition-colors outline-none placeholder:text-fg hover:bg-surface-1 focus:border-fg focus:bg-surface-1 focus:placeholder:text-fg-muted"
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
            <X size={14} />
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
            <div className="px-2.5 pt-1 pb-1.5 text-[12px] text-fg-muted">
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
          <NavItem key={key} icon={<Icon size={16} aria-hidden />} label={label} active={current === key} onClick={() => onNav(key)}>
            {key === "integrations" && integrationsAlert && <StatusDot tone={integrationsAlert} />}
          </NavItem>
        ))}
        <NavItem icon={<Contrast size={16} aria-hidden />} label={themeLabel} active={false} onClick={flipTheme} />
      </nav>

      <div className="shrink-0">
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="flex h-8 w-full items-center gap-2.5 rounded-lg px-1.5 text-left transition-colors hover:bg-surface-1 data-[state=open]:bg-surface-1"
              aria-label="Account"
            >
              <Avatar user={user} size={22} />
              <span className="min-w-0 flex-1 truncate text-[13px] text-fg">{user.display_name || user.email.split("@")[0]}</span>
              <MoreHorizontal size={13} className="text-fg-subtle" />
            </button>
          </MenuTrigger>
          <MenuContent side="top" align="start" className="w-60">
            <MenuLabel>{isVisitor(user) ? "No account: only this browser opens your chats" : user.email}</MenuLabel>
            <MenuItem icon={<UserPen size={13} />} onSelect={() => onNav("profile")}>
              Edit profile
            </MenuItem>
            <MenuSeparator />
            <MenuLabel>Theme</MenuLabel>
            <MenuRadio
              value={theme}
              onChange={onTheme}
              options={[
                { value: "system", label: "System", icon: <Monitor size={13} /> },
                { value: "light", label: "Light", icon: <Sun size={13} /> },
                { value: "dark", label: "Dark", icon: <Moon size={13} /> },
              ]}
            />
            <MenuSeparator />
            <MenuItem icon={<LogOut size={13} />} onSelect={onLogout}>
              {isVisitor(user) ? "Leave and lose these chats" : "Sign out"}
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
      className={`flex h-[30px] w-full items-center gap-2.5 rounded-lg px-2.5 text-[13px] text-fg transition-colors hover:bg-surface-1 ${active ? "bg-surface-1 font-medium" : ""}`}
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
          className="h-7 min-w-0 flex-1 rounded-lg border border-border-strong bg-surface-1 px-2 text-[13.5px] outline-none focus:border-fg"
          value={title}
          autoFocus
          onFocus={(e) => e.currentTarget.select()}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => setEditing(false)}
          onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
          aria-label="Conversation title"
        />
        <button type="submit" className="flex size-6 items-center justify-center rounded-md text-fg-muted hover:text-fg" aria-label="Save title" onMouseDown={(e) => e.preventDefault()}>
          <Check size={13} />
        </button>
      </form>
    );

  return (
    <div
      className={`group relative flex h-[30px] items-center rounded-lg transition-colors ${
        active ? "bg-surface-1 font-semibold" : "hover:bg-surface-1"
      }`}
    >
      <button
        type="button"
        className={`flex h-full min-w-0 flex-1 items-center gap-2 pr-1 pl-2.5 text-left text-[13px] text-fg ${unread ? "font-semibold" : ""}`}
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
              className="mr-1 flex size-6 shrink-0 items-center justify-center rounded-md text-fg-muted opacity-0 transition-opacity outline-none group-hover:opacity-100 hover:bg-surface-2 hover:text-fg focus-visible:opacity-100 data-[state=open]:opacity-100"
              aria-label="Conversation options"
            >
              <MoreHorizontal size={13} />
            </button>
          </MenuTrigger>
        </Tooltip>
        <MenuContent align="start" className="w-44">
          <MenuItem
            icon={<Pencil size={13} />}
            onSelect={() => {
              setTitle(t.title);
              setEditing(true);
            }}
          >
            Rename
          </MenuItem>
          <MenuItem
            danger
            icon={<Trash2 size={13} />}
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
