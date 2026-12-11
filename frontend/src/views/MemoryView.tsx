import { Brain, Check, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { MemoryItem } from "../api/types";
import { MobileMenuButton } from "../components/shell/ShellContext";
import { Badge, Button, Callout, EmptyState, IconButton, Skeleton, useToast, type Tone } from "../components/ui";

const KIND_TONE: Record<MemoryItem["kind"], Tone> = { fact: "neutral", preference: "accent", instruction: "violet" };

/** What Nexus remembers about the signed-in user, fully editable by them. */
export function MemoryView() {
  const toast = useToast();
  const [items, setItems] = useState<MemoryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  // Forgetting waits a few seconds so it can be undone.
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const timers = useRef(new Map<string, number>());

  const load = useCallback(
    () =>
      api
        .memories()
        .then((m) => {
          setItems(m);
          setError(null);
        })
        .catch((e: unknown) => {
          setItems((x) => x ?? []);
          setError(e instanceof Error ? e.message : String(e));
        }),
    [],
  );
  useEffect(() => {
    void load();
    const pending = timers.current;
    return () => {
      // Leaving the page: carry out pending deletions now.
      for (const [id, t] of pending) {
        window.clearTimeout(t);
        void api.deleteMemory(id).catch(() => undefined);
      }
      pending.clear();
    };
  }, [load]);

  async function act(fn: () => Promise<unknown>) {
    try {
      await fn();
      await load();
      return true;
    } catch (e) {
      toast.show(e instanceof Error ? e.message : String(e), { kind: "error" });
      return false;
    }
  }

  function forget(m: MemoryItem) {
    setHidden((h) => new Set(h).add(m.id));
    const t = window.setTimeout(() => {
      timers.current.delete(m.id);
      void act(() => api.deleteMemory(m.id)).then(() => setHidden((h) => (h.delete(m.id) ? new Set(h) : h)));
    }, 5000);
    timers.current.set(m.id, t);
    toast.show("Memory forgotten", {
      kind: "info",
      duration: 5000,
      action: {
        label: "Undo",
        onClick: () => {
          window.clearTimeout(timers.current.get(m.id));
          timers.current.delete(m.id);
          setHidden((h) => {
            const n = new Set(h);
            n.delete(m.id);
            return n;
          });
        },
      },
    });
  }

  const q = query.trim().toLowerCase();
  const shown = (items ?? []).filter((m) => !hidden.has(m.id) && (!q || m.text.toLowerCase().includes(q)));

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" data-testid="memory-panel">
      <header className="shrink-0 border-b border-border px-4 py-4 sm:px-6 sm:py-5">
        <div className="flex items-center gap-2">
          <MobileMenuButton />
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-fg">Memory</h1>
        </div>
        <p className="mt-0.5 text-[13px] text-fg-muted">What Nexus remembers about you across conversations. Edit or remove anything.</p>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-3xl space-y-5 px-4 py-6 sm:px-6">
          <form
            className="flex gap-2 rounded-2xl border border-border-strong bg-surface-1 p-1.5 pl-4 shadow-[var(--shadow-raised)] focus-within:border-accent/50"
            onSubmit={(e) => {
              e.preventDefault();
              const text = draft.trim();
              if (text)
                void act(() => api.addMemory(text)).then((ok) => {
                  if (ok) {
                    setDraft("");
                    toast.show("Saved to memory", { kind: "success" });
                  }
                });
            }}
          >
            <input
              className="h-9 min-w-0 flex-1 bg-transparent text-[14px] text-fg outline-none placeholder:text-fg-subtle"
              placeholder="Add something to remember, e.g. I prefer metric units"
              maxLength={300}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-label="New memory"
            />
            <Button type="submit" variant="primary" disabled={!draft.trim()} aria-label="Add memory">
              <Plus size={15} /> Add
            </Button>
          </form>

          {error && <Callout tone="danger">{error}</Callout>}

          {items && items.length > 5 && (
            <div className="relative">
              <Search size={14} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-fg-subtle" />
              <input
                className="h-9 w-full rounded-lg border border-border bg-surface-1 pr-3 pl-9 text-[13px] text-fg outline-none placeholder:text-fg-subtle focus:border-accent"
                placeholder={`Search ${items.length} memories`}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="Search memories"
              />
            </div>
          )}

          {items === null ? (
            <div className="space-y-2">
              {[0, 1, 2, 3].map((i) => (
                <Skeleton key={i} className="h-16 w-full !rounded-xl" />
              ))}
            </div>
          ) : shown.length === 0 ? (
            q ? (
              <p className="py-8 text-center text-[13px] text-fg-subtle">No memories match “{query}”.</p>
            ) : (
              <EmptyState icon={<Brain size={18} />} title="Nothing remembered yet">
                Tell Nexus about yourself in a chat (“remember that I prefer…”) or add something above.
              </EmptyState>
            )
          ) : (
            <ul className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-surface-1">
              {shown.map((m) => (
                <li key={m.id} className="group px-4 py-3 transition-colors hover:bg-surface-2/40">
                  {editing?.id === m.id ? (
                    <form
                      className="flex items-center gap-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (editing.text.trim()) void act(() => api.editMemory(m.id, editing.text.trim())).then((ok) => ok && setEditing(null));
                      }}
                    >
                      <input
                        autoFocus
                        className="h-9 min-w-0 flex-1 rounded-lg border border-accent/50 bg-surface-1 px-3 text-[14px] text-fg outline-none"
                        value={editing.text}
                        maxLength={300}
                        onChange={(e) => setEditing({ id: m.id, text: e.target.value })}
                        onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
                        aria-label="Edit memory"
                      />
                      <IconButton label="Save" type="submit" variant="primary" size="sm">
                        <Check size={14} />
                      </IconButton>
                      <IconButton label="Cancel" size="sm" onClick={() => setEditing(null)}>
                        <X size={14} />
                      </IconButton>
                    </form>
                  ) : (
                    <div className="flex items-start gap-3">
                      <p className="min-w-0 flex-1 text-[14px] leading-relaxed text-fg">{m.text}</p>
                      <div className="flex shrink-0 gap-0.5 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
                        <IconButton label="Edit" size="sm" onClick={() => setEditing({ id: m.id, text: m.text })}>
                          <Pencil size={13} />
                        </IconButton>
                        <IconButton label="Forget" size="sm" className="hover:!text-danger" onClick={() => forget(m)}>
                          <Trash2 size={13} />
                        </IconButton>
                      </div>
                    </div>
                  )}
                  <div className="mt-1.5 flex items-center gap-2 text-[11.5px] text-fg-subtle">
                    <Badge tone={KIND_TONE[m.kind]}>{m.kind}</Badge>
                    {new Date(m.updated_at).toLocaleDateString([], { dateStyle: "medium" })}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
