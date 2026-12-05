import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { MemoryItem } from "../api/types";
import { Badge, Button, Spinner } from "./ui";

/** What Nexus remembers about the signed-in user, fully editable by them. */
export function MemoryPanel({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<MemoryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);

  const load = () =>
    api
      .memories()
      .then(setItems)
      .catch((e: unknown) => {
        setItems([]);
        setError(e instanceof Error ? e.message : String(e));
      });
  useEffect(() => {
    void load();
  }, []);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="fixed inset-0 z-20 flex justify-end bg-black/20" onClick={onClose}>
      <div
        className="flex h-full w-full max-w-md flex-col border-l border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Memory"
        data-testid="memory-panel"
      >
        <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
          <div>
            <h2 className="font-semibold">Memory</h2>
            <p className="text-xs text-zinc-500">What Nexus remembers about you across conversations.</p>
          </div>
          <Button variant="ghost" onClick={onClose} aria-label="Close">
            <X size={16} />
          </Button>
        </div>
        <form
          className="flex gap-2 border-b border-zinc-200 p-3 dark:border-zinc-800"
          onSubmit={(e) => {
            e.preventDefault();
            const text = draft.trim();
            if (text) void act(() => api.addMemory(text)).then(() => setDraft(""));
          }}
        >
          <input
            className="min-w-0 flex-1 rounded-lg border border-zinc-300 bg-transparent px-2 py-1.5 text-sm dark:border-zinc-700"
            placeholder="Add something to remember…"
            maxLength={300}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <Button type="submit" disabled={!draft.trim()} aria-label="Add memory">
            <Plus size={14} />
          </Button>
        </form>
        <div className="flex-1 overflow-y-auto p-3">
          {error && <p className="mb-2 rounded-md bg-red-50 p-2 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">{error}</p>}
          {items === null && <Spinner />}
          {items?.length === 0 && !error && (
            <p className="p-4 text-center text-sm text-zinc-500">
              Nothing yet. Tell Nexus about yourself ("remember that I prefer…") and it will be saved here.
            </p>
          )}
          <ul className="space-y-2">
            {items?.map((m) => (
              <li key={m.id} className="group rounded-lg border border-zinc-200 p-2.5 dark:border-zinc-800">
                {editing?.id === m.id ? (
                  <form
                    className="flex gap-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void act(() => api.editMemory(m.id, editing.text.trim())).then(() => setEditing(null));
                    }}
                  >
                    <input
                      autoFocus
                      className="min-w-0 flex-1 rounded border border-zinc-300 bg-transparent px-2 py-1 text-sm dark:border-zinc-700"
                      value={editing.text}
                      maxLength={300}
                      onChange={(e) => setEditing({ id: m.id, text: e.target.value })}
                    />
                    <Button type="submit" variant="ghost" aria-label="Save">
                      <Check size={14} />
                    </Button>
                  </form>
                ) : (
                  <div className="flex items-start gap-2">
                    <p className="flex-1 text-sm">{m.text}</p>
                    <div className="flex opacity-0 transition-opacity group-hover:opacity-100">
                      <Button variant="ghost" className="px-1.5" onClick={() => setEditing({ id: m.id, text: m.text })} aria-label="Edit">
                        <Pencil size={13} />
                      </Button>
                      <Button variant="ghost" className="px-1.5" onClick={() => void act(() => api.deleteMemory(m.id))} aria-label="Forget">
                        <Trash2 size={13} />
                      </Button>
                    </div>
                  </div>
                )}
                <div className="mt-1 flex items-center gap-2 text-[11px] text-zinc-500">
                  <Badge className="bg-zinc-50 text-zinc-600 ring-zinc-500/20 dark:bg-zinc-800 dark:text-zinc-300">{m.kind}</Badge>
                  {new Date(m.updated_at).toLocaleDateString()}
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
