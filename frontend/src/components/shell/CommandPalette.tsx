import { Command } from "cmdk";
import { Activity, Blocks, Brain, CalendarClock, Cloud, Cpu, FolderOpen, KeyRound, MessageSquare, Monitor, Moon, PanelLeft, Search, SquarePen, Sun, UserPen } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import type { ModelOption, ServerStatus, Thread } from "../../api/types";
import type { ThemePref } from "../../lib/theme";
import { serverName } from "../../lib/serverMeta";
import { Kbd, ServerTile } from "../ui";
import type { NavKey } from "../Sidebar";

/** ⌘K: jump to conversations and views, start a chat, switch model or theme. */
export function CommandPalette({
  open,
  onOpenChange,
  threads,
  servers,
  models,
  currentModel,
  canSwitchModel,
  onNewChat,
  onOpenThread,
  onNav,
  onOpenIntegration,
  onTheme,
  onModel,
  onToggleSidebar,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  threads: Thread[];
  servers: ServerStatus[];
  models: ModelOption[];
  currentModel: string | null;
  canSwitchModel: boolean;
  onNewChat: () => void;
  onOpenThread: (id: string) => void;
  onNav: (k: NavKey) => void;
  onOpenIntegration: (name: string) => void;
  onTheme: (t: ThemePref) => void;
  onModel: (id: string) => void;
  onToggleSidebar: () => void;
}) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Thread[]>([]);

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  // Messages and answers are searched on the server; titles are filtered here too.
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setFound([]);
      return;
    }
    let live = true;
    const t = setTimeout(() => {
      api
        .threads(q)
        .then((ts) => live && setFound(ts))
        .catch(() => undefined);
    }, 200);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [query]);

  const run = (fn: () => void) => () => {
    onOpenChange(false);
    fn();
  };
  const recent = threads.slice(0, query ? 50 : 6);
  const extra = found.filter((f) => !recent.some((r) => r.id === f.id));
  const attention = servers.filter((s) => s.state === "needs_auth" || s.state === "failed");

  return (
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label="Command palette"
      shouldFilter
      filter={match}
      overlayClassName="fixed inset-0 z-50 animate-fade-in bg-overlay backdrop-blur-[2px]"
      contentClassName="fixed top-[14vh] left-1/2 z-50 w-[calc(100vw-2rem)] max-w-[620px] -translate-x-1/2 animate-scale-in overflow-hidden rounded-2xl border border-border-strong bg-surface-1 shadow-[var(--shadow-pop)]"
    >
      <div className="flex items-center gap-3 border-b border-border px-4">
        <Search size={14} className="shrink-0 text-fg-subtle" />
        <Command.Input
          value={query}
          onValueChange={setQuery}
          placeholder="Search conversations, views and actions…"
          className="h-13 w-full bg-transparent py-4 text-[13px] text-fg outline-none placeholder:text-fg-subtle"
        />
        <Kbd>Esc</Kbd>
      </div>
      <Command.List className="max-h-[min(60vh,460px)] overflow-y-auto p-2 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1.5 [&_[cmdk-group-heading]]:text-[12px] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-fg-subtle">
        <Command.Empty className="px-3 py-10 text-center text-[13px] text-fg-subtle">Nothing found for “{query}”.</Command.Empty>

        <Command.Group heading="Actions">
          <Item icon={<SquarePen size={13} />} onSelect={run(onNewChat)} shortcut="⇧⌘O">
            New chat
          </Item>
          <Item icon={<PanelLeft size={13} />} onSelect={run(onToggleSidebar)} shortcut="⌘B">
            Toggle sidebar
          </Item>
        </Command.Group>

        {(recent.length > 0 || extra.length > 0) && (
          <Command.Group heading="Conversations">
            {[...recent, ...extra].map((t) => (
              <Item key={t.id} value={`${t.title} §${t.id}`} keywords={extra.includes(t) ? [query] : undefined} icon={<MessageSquare size={13} />} onSelect={run(() => onOpenThread(t.id))}>
                <span className="truncate">{t.title}</span>
                {t.unread && <span className="size-1.5 shrink-0 rounded-full bg-info" />}
              </Item>
            ))}
          </Command.Group>
        )}

        <Command.Group heading="Go to">
          <Item icon={<Blocks size={13} />} onSelect={run(() => onNav("integrations"))}>
            Integrations
          </Item>
          <Item icon={<CalendarClock size={13} />} onSelect={run(() => onNav("schedules"))}>
            Schedules
          </Item>
          <Item icon={<Activity size={13} />} onSelect={run(() => onNav("activity"))}>
            Activity
          </Item>
          <Item icon={<Brain size={13} />} onSelect={run(() => onNav("memory"))}>
            Memory
          </Item>
          <Item icon={<UserPen size={13} />} onSelect={run(() => onNav("profile"))}>
            Profile
          </Item>
          <Item icon={<FolderOpen size={13} />} onSelect={run(() => onNav("files"))}>
            Files
          </Item>
        </Command.Group>

        {attention.length > 0 && (
          <Command.Group heading="Integrations that need you">
            {attention.map((s) => (
              <Item key={s.name} value={`integration ${s.name} ${serverName(s.name)}`} icon={<ServerTile name={s.name} size="xs" />} onSelect={run(() => onOpenIntegration(s.name))}>
                {s.state === "needs_auth" ? `Connect ${serverName(s.name)}` : `${serverName(s.name)} failed: open`}
                <KeyRound size={12} className="ml-auto text-warn" />
              </Item>
            ))}
          </Command.Group>
        )}

        {canSwitchModel && models.length > 1 && (
          <Command.Group heading="Model for this conversation">
            {models.map((m) => (
              <Item
                key={m.id}
                value={`model ${m.label}`}
                disabled={!m.available}
                icon={m.local ? <Cpu size={13} /> : <Cloud size={13} />}
                onSelect={run(() => onModel(m.id))}
              >
                {m.label}
                {m.id === currentModel && <span className="ml-auto text-[12.5px] text-accent-fg">current</span>}
                {!m.available && <span className="ml-auto truncate text-[12.5px] text-fg-subtle">{m.reason}</span>}
              </Item>
            ))}
          </Command.Group>
        )}

        <Command.Group heading="Theme">
          <Item icon={<Monitor size={13} />} value="theme system" onSelect={run(() => onTheme("system"))}>
            Use system theme
          </Item>
          <Item icon={<Sun size={13} />} value="theme light" onSelect={run(() => onTheme("light"))}>
            Light theme
          </Item>
          <Item icon={<Moon size={13} />} value="theme dark" onSelect={run(() => onTheme("dark"))}>
            Dark theme
          </Item>
        </Command.Group>
      </Command.List>
      <div className="flex items-center gap-3 border-t border-border bg-surface-2/50 px-4 py-2 text-[12.5px] text-fg-subtle">
        <span className="flex items-center gap-1">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> move
        </span>
        <span className="flex items-center gap-1">
          <Kbd>⏎</Kbd> open
        </span>
        <span className="ml-auto flex items-center gap-1">
          <Kbd>⌘</Kbd>
          <Kbd>K</Kbd> anywhere
        </span>
      </div>
    </Command.Dialog>
  );
}

/** Word-prefix matching (cmdk's fuzzy default matched letters scattered across titles).
 * Text after "§" only keeps values unique and is not searched. */
function match(value: string, search: string, keywords?: string[]): number {
  const hay = `${value.split("§")[0]} ${(keywords ?? []).join(" ")}`.toLowerCase();
  const terms = search.toLowerCase().trim().split(/\s+/).filter(Boolean);
  if (!terms.length) return 1;
  let score = 0;
  for (const t of terms) {
    const i = hay.indexOf(t);
    if (i < 0) return 0;
    score += i === 0 ? 3 : /\s/.test(hay[i - 1] ?? "") ? 2 : 1;
  }
  return score / (terms.length * 3);
}

function Item({
  children,
  icon,
  shortcut,
  value,
  keywords,
  disabled,
  onSelect,
}: {
  children: ReactNode;
  icon: ReactNode;
  shortcut?: string;
  value?: string;
  keywords?: string[];
  disabled?: boolean;
  onSelect: () => void;
}) {
  return (
    <Command.Item
      value={value}
      keywords={keywords}
      disabled={disabled}
      onSelect={onSelect}
      className="flex h-9 cursor-default items-center gap-3 rounded-lg px-2.5 text-[13px] text-fg select-none data-[disabled=true]:opacity-40 data-[selected=true]:bg-surface-2"
    >
      <span className="flex w-4 shrink-0 justify-center text-fg-muted">{icon}</span>
      <span className="flex min-w-0 flex-1 items-center gap-2">{children}</span>
      {shortcut && <Kbd>{shortcut}</Kbd>}
    </Command.Item>
  );
}
