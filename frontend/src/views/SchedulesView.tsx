import { CalendarClock, MessageSquare, Pause, Play, Plus, Trash2, Zap } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { Schedule } from "../api/types";
import { MobileMenuButton } from "../components/shell/ShellContext";
import { Badge, Button, Callout, Dialog, EmptyState, IconButton, Skeleton, useConfirm, useToast, type Tone } from "../components/ui";

const DAY_OPTIONS = [
  { value: "daily", label: "Every day" },
  { value: "weekdays", label: "Weekdays" },
  { value: "weekends", label: "Weekends" },
  { value: "mon", label: "Mondays" },
  { value: "fri", label: "Fridays" },
  { value: "once", label: "Once, on a date" },
];

const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD, local

const STATUS_TONE: Record<string, Tone> = { completed: "ok", running: "accent", awaiting_approval: "warn", error: "danger", interrupted: "neutral" };

/** Tasks Nexus runs by itself at set times; each run's answer is a new conversation. */
export function SchedulesView({ onOpenThread }: { onOpenThread: (id: string) => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [items, setItems] = useState<Schedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(
    () =>
      api
        .schedules()
        .then((s) => {
          setItems(s);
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
    const timer = setInterval(() => void load(), 15_000); // runs finish in the background
    return () => clearInterval(timer);
  }, [load]);

  async function act(fn: () => Promise<unknown>, done?: string) {
    try {
      await fn();
      await load();
      if (done) toast.show(done, { kind: "success" });
      return true;
    } catch (e) {
      toast.show(e instanceof Error ? e.message : String(e), { kind: "error" });
      return false;
    }
  }

  const active = items?.filter((s) => s.enabled) ?? [];
  const paused = items?.filter((s) => !s.enabled) ?? [];

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" data-testid="schedules-panel">
      <header className="shrink-0 border-b border-border px-4 py-4 sm:px-6 sm:py-5">
        <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
          <div className="min-w-[min(100%,20rem)] flex-1">
            <div className="flex items-center gap-2">
              <MobileMenuButton />
              <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-fg">Scheduled tasks</h1>
            </div>
            <p className="mt-0.5 text-[13px] text-fg-muted">Nexus runs these by itself; each answer opens as a new conversation.</p>
          </div>
          <Button variant="primary" onClick={() => setCreating(true)} aria-label="New scheduled task">
            <Plus size={15} /> New task
          </Button>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-3xl space-y-8 px-4 py-6 sm:px-6">
          {error && <Callout tone="danger">{error}</Callout>}
          {items === null ? (
            <div className="space-y-3">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-28 w-full !rounded-2xl" />
              ))}
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={<CalendarClock size={18} />}
              title="No scheduled tasks yet"
              action={
                <Button variant="primary" onClick={() => setCreating(true)}>
                  <Plus size={15} /> New task
                </Button>
              }
            >
              Create one here, or just ask in a chat: “every weekday at 8, summarize the top tech news” or “remind me tomorrow at 9 to call the bank”.
            </EmptyState>
          ) : (
            <>
              {active.length > 0 && <Group title="Active" items={active} onOpenThread={onOpenThread} act={act} confirm={confirm} />}
              {paused.length > 0 && <Group title="Paused or done" items={paused} onOpenThread={onOpenThread} act={act} confirm={confirm} />}
              <p className="text-center text-[12px] text-fg-subtle">
                Tip: ask in a chat — “every Monday at 9, list my open GitHub issues” — and Nexus creates the task for you.
              </p>
            </>
          )}
        </div>
      </div>

      <NewTaskDialog
        open={creating}
        onOpenChange={setCreating}
        onCreate={async (body) => {
          const ok = await act(() => api.createSchedule(body), "Scheduled task created");
          if (ok) setCreating(false);
        }}
      />
    </div>
  );
}

function Group({
  title,
  items,
  onOpenThread,
  act,
  confirm,
}: {
  title: string;
  items: Schedule[];
  onOpenThread: (id: string) => void;
  act: (fn: () => Promise<unknown>, done?: string) => Promise<boolean>;
  confirm: ReturnType<typeof useConfirm>;
}) {
  return (
    <section>
      <h2 className="mb-2.5 text-[12px] font-medium text-fg-subtle">
        {title} · {items.length}
      </h2>
      <ul className="space-y-2.5">
        {items.map((s) => (
          <li
            key={s.id}
            className={`group animate-rise-in rounded-2xl border border-border bg-surface-1 p-4 transition-colors hover:border-border-strong ${s.enabled ? "" : "opacity-70"}`}
          >
            <div className="flex items-start gap-3">
              <span className={`flex size-9 shrink-0 items-center justify-center rounded-xl ${s.enabled ? "bg-accent-soft text-accent-fg" : "bg-surface-2 text-fg-subtle"}`}>
                <CalendarClock size={17} />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-[14px] font-medium text-fg">{s.title}</p>
                <p className="text-[12.5px] text-fg-muted">
                  {s.when} <span className="text-fg-subtle">· {s.timezone}</span>
                </p>
                <p className="mt-2 line-clamp-2 text-[13px] text-fg-muted">{s.prompt}</p>
              </div>
              <div className="flex shrink-0 gap-0.5">
                <IconButton label="Run now" size="sm" onClick={() => void act(() => api.runSchedule(s.id), `Started “${s.title}”`)}>
                  <Zap size={14} />
                </IconButton>
                {!(s.days === "once" && !s.enabled && s.last_run_at) && (
                  <IconButton label={s.enabled ? "Pause" : "Resume"} size="sm" onClick={() => void act(() => api.setScheduleEnabled(s.id, !s.enabled))}>
                    {s.enabled ? <Pause size={14} /> : <Play size={14} />}
                  </IconButton>
                )}
                <IconButton
                  label="Delete"
                  size="sm"
                  className="hover:!text-danger"
                  onClick={async () => {
                    if (await confirm({ title: "Delete scheduled task?", description: `“${s.title}” will no longer run.`, confirm: "Delete", danger: true }))
                      void act(() => api.deleteSchedule(s.id), "Scheduled task deleted");
                  }}
                >
                  <Trash2 size={14} />
                </IconButton>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border pt-3 text-[12px] text-fg-subtle">
              {s.enabled && s.next_run_at ? (
                <span>Next run {new Date(s.next_run_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span>
              ) : (
                <span>{s.days === "once" && s.last_run_at ? "Done" : "Paused"}</span>
              )}
              {s.last_status && (
                <Badge tone={STATUS_TONE[s.last_status] ?? "neutral"}>last run {s.last_status.replace("_", " ")}</Badge>
              )}
              <span className="flex-1" />
              {s.last_thread_id && (
                <button type="button" className="flex items-center gap-1 font-medium text-accent-fg hover:underline" onClick={() => onOpenThread(s.last_thread_id!)}>
                  <MessageSquare size={12} /> Open last result
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function NewTaskDialog({
  open,
  onOpenChange,
  onCreate,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreate: (body: { title: string; prompt: string; at_time: string; days: string; date?: string }) => Promise<void>;
}) {
  const [draft, setDraft] = useState({ title: "", prompt: "", at_time: "08:00", days: "daily", date: today() });
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) setDraft((d) => ({ ...d, title: "", prompt: "" }));
  }, [open]);
  const once = draft.days === "once";
  const ready = draft.title.trim() && draft.prompt.trim() && draft.at_time && (!once || draft.date);
  const input = "h-9 w-full rounded-lg border border-border-strong bg-surface-1 px-3 text-[13px] text-fg outline-none placeholder:text-fg-subtle focus:border-accent";

  async function submit() {
    if (!ready || busy) return;
    const { date, ...rest } = draft;
    setBusy(true);
    await onCreate({ ...rest, title: draft.title.trim(), prompt: draft.prompt.trim(), ...(once ? { date } : {}) });
    setBusy(false);
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="New scheduled task"
      description="Nexus runs the prompt at the time you choose and opens the answer as a new conversation."
      width="max-w-lg"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="primary" disabled={!ready || busy} onClick={() => void submit()} aria-label="Add schedule">
            Create task
          </Button>
        </>
      }
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <label className="block space-y-1">
          <span className="text-[12px] font-medium text-fg-muted">Title</span>
          <input className={input} placeholder="Morning tech news" maxLength={80} value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} autoFocus />
        </label>
        <label className="block space-y-1">
          <span className="text-[12px] font-medium text-fg-muted">What to do</span>
          <textarea
            className={`${input} h-auto resize-none py-2`}
            rows={3}
            placeholder="Give me the 5 most important tech stories of today with links."
            maxLength={4000}
            value={draft.prompt}
            onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
          />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-fg-muted">When</span>
            <select className={input} value={draft.days} onChange={(e) => setDraft({ ...draft, days: e.target.value })} aria-label="Days">
              {DAY_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-fg-muted">Time</span>
            <input type="time" className={input} value={draft.at_time} onChange={(e) => setDraft({ ...draft, at_time: e.target.value })} aria-label="Time" />
          </label>
        </div>
        {once && (
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-fg-muted">Date</span>
            <input type="date" className={input} min={today()} value={draft.date} onChange={(e) => setDraft({ ...draft, date: e.target.value })} aria-label="Date" />
          </label>
        )}
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}
