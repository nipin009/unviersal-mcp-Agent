import { CalendarClock, Pause, Play, Plus, Trash2, X, Zap } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Schedule } from "../api/types";
import { Badge, Button, Spinner } from "./ui";

const DAY_OPTIONS = [
  { value: "daily", label: "Every day" },
  { value: "weekdays", label: "Weekdays" },
  { value: "weekends", label: "Weekends" },
  { value: "mon", label: "Mondays" },
  { value: "fri", label: "Fridays" },
  { value: "once", label: "Once, on…" },
];

const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD, local

const STATUS_TONE: Record<string, string> = {
  completed: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-950 dark:text-emerald-300",
  running: "bg-indigo-50 text-indigo-700 ring-indigo-600/20 dark:bg-indigo-950 dark:text-indigo-300",
  awaiting_approval: "bg-amber-50 text-amber-700 ring-amber-600/20 dark:bg-amber-950 dark:text-amber-300",
  error: "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-950 dark:text-red-300",
};

/** Tasks Nexus runs by itself at set times; each run's answer is a new conversation. */
export function SchedulesPanel({ onClose, onOpenThread }: { onClose: () => void; onOpenThread: (id: string) => void }) {
  const [items, setItems] = useState<Schedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState({ title: "", prompt: "", at_time: "08:00", days: "daily", date: today() });

  const load = () =>
    api
      .schedules()
      .then(setItems)
      .catch((e: unknown) => {
        setItems([]);
        setError(e instanceof Error ? e.message : String(e));
      });
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000); // runs finish in the background
    return () => clearInterval(timer);
  }, []);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await load();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  const input = "w-full rounded-lg border border-zinc-300 bg-transparent px-2 py-1.5 text-sm dark:border-zinc-700";
  const once = draft.days === "once";
  const ready = draft.title.trim() && draft.prompt.trim() && draft.at_time && (!once || draft.date);

  return (
    <div className="fixed inset-0 z-20 flex justify-end bg-black/20" onClick={onClose}>
      <div
        className="flex h-full w-full max-w-md flex-col border-l border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Scheduled tasks"
        data-testid="schedules-panel"
      >
        <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
          <div>
            <h2 className="font-semibold">Scheduled tasks</h2>
            <p className="text-xs text-zinc-500">Nexus runs these by itself; each answer opens as a new conversation.</p>
          </div>
          <Button variant="ghost" onClick={onClose} aria-label="Close">
            <X size={16} />
          </Button>
        </div>
        <form
          className="space-y-2 border-b border-zinc-200 p-3 dark:border-zinc-800"
          onSubmit={(e) => {
            e.preventDefault();
            if (!ready) return;
            const { date, ...rest } = draft;
            const body = { ...rest, title: draft.title.trim(), prompt: draft.prompt.trim(), ...(once ? { date } : {}) };
            void act(() => api.createSchedule(body)).then((ok) => ok && setDraft({ ...draft, title: "", prompt: "" }));
          }}
        >
          <input className={input} placeholder="Title, e.g. Morning tech news" maxLength={80} value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
          <textarea
            className={`${input} resize-none`}
            rows={2}
            placeholder="What to do, e.g. Give me the 5 most important tech stories of today with links."
            maxLength={4000}
            value={draft.prompt}
            onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
          />
          <div className="flex gap-2">
            <input type="time" className={`${input} w-32`} value={draft.at_time} onChange={(e) => setDraft({ ...draft, at_time: e.target.value })} aria-label="Time" />
            <select className={`${input} flex-1`} value={draft.days} onChange={(e) => setDraft({ ...draft, days: e.target.value })} aria-label="Days">
              {DAY_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            {once && (
              <input type="date" className={`${input} w-36`} min={today()} value={draft.date} onChange={(e) => setDraft({ ...draft, date: e.target.value })} aria-label="Date" />
            )}
            <Button type="submit" variant="primary" disabled={!ready} aria-label="Add schedule">
              <Plus size={14} />
            </Button>
          </div>
          <p className="text-[11px] text-zinc-500">
            Or just ask in a chat: "every weekday at 8, summarize the top tech news" or "remind me tomorrow at 9 to call the bank".
          </p>
        </form>
        <div className="flex-1 overflow-y-auto p-3">
          {error && <p className="mb-2 rounded-md bg-red-50 p-2 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">{error}</p>}
          {items === null && <Spinner />}
          {items?.length === 0 && !error && <p className="p-4 text-center text-sm text-zinc-500">No scheduled tasks yet.</p>}
          <ul className="space-y-2">
            {items?.map((s) => (
              <li key={s.id} className={`rounded-lg border border-zinc-200 p-2.5 dark:border-zinc-800 ${s.enabled ? "" : "opacity-60"}`}>
                <div className="flex items-start gap-2">
                  <CalendarClock size={15} className="mt-0.5 shrink-0 text-indigo-500" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium">{s.title}</p>
                    <p className="text-xs text-zinc-500">
                      {s.when} ({s.timezone})
                    </p>
                    <p className="mt-1 line-clamp-2 text-xs text-zinc-600 dark:text-zinc-400">{s.prompt}</p>
                  </div>
                  <div className="flex shrink-0">
                    <Button variant="ghost" className="px-1.5" title="Run now" aria-label="Run now" onClick={() => void act(() => api.runSchedule(s.id))}>
                      <Zap size={13} />
                    </Button>
                    {!(s.days === "once" && !s.enabled && s.last_run_at) && (
                      <Button
                        variant="ghost"
                        className="px-1.5"
                        title={s.enabled ? "Pause" : "Resume"}
                        aria-label={s.enabled ? "Pause" : "Resume"}
                        onClick={() => void act(() => api.setScheduleEnabled(s.id, !s.enabled))}
                      >
                        {s.enabled ? <Pause size={13} /> : <Play size={13} />}
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      className="px-1.5"
                      title="Delete"
                      aria-label="Delete"
                      onClick={() => {
                        if (confirm(`Delete the scheduled task "${s.title}"?`)) void act(() => api.deleteSchedule(s.id));
                      }}
                    >
                      <Trash2 size={13} />
                    </Button>
                  </div>
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-zinc-500">
                  {s.enabled && s.next_run_at && <span>Next: {new Date(s.next_run_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span>}
                  {!s.enabled && <span>Paused</span>}
                  {s.last_status && (
                    <Badge className={STATUS_TONE[s.last_status] ?? "bg-zinc-50 text-zinc-600 ring-zinc-500/20 dark:bg-zinc-800 dark:text-zinc-300"}>
                      {s.last_status.replace("_", " ")}
                    </Badge>
                  )}
                  {s.last_thread_id && (
                    <button type="button" className="text-indigo-600 hover:underline" onClick={() => onOpenThread(s.last_thread_id!)}>
                      Open last result
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
