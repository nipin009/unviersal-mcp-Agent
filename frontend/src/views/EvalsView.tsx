import { ArrowDown, ArrowUp, Check, ChevronRight, FlaskConical, Play, Square, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { EvalMetricScore, EvalOverview, EvalResult, EvalRun, EvalRunDetail, EvalScores, EvalTrendPoint } from "../api/types";
import { Badge, Button, Callout, EmptyState, Skeleton, Spinner, useConfirm } from "../components/ui";
import { LineChart, StackedRows } from "./charts";
import { SEGMENTS } from "./TimeBreakdown";

const pct = (x: number | null | undefined) => (x == null ? "–" : `${(x * 100).toFixed(x === 1 || x === 0 ? 0 : 1)}%`);
const whole = (x: number) => `${Math.round(x * 100)}%`;
const secs = (s: number | null | undefined) => (s == null ? "–" : s < 90 ? `${s.toFixed(1)} s` : `${(s / 60).toFixed(1)} min`);
const num = (n: number | null | undefined) => (n == null ? "–" : n.toLocaleString());
const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

const GROUPS = ["Answer quality", "Agent behaviour", "Performance"] as const;
const STATUS: Record<EvalRun["status"], string> = {
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  stopped: "Stopped",
  interrupted: "Interrupted",
};
const TABS = ["Scores", "Tasks", "Performance", "Runs"] as const;

/** The run whose scores stand for the agent now: the last complete one. */
export const latestFull = (runs: EvalRun[]) => runs.find((r) => r.is_full && r.summary);

/** Admin only: how well the agent does on the eval tasks, metric by metric and run by run. */
export function EvalsView({ refreshKey, days }: { refreshKey: number; days: number }) {
  const [data, setData] = useState<EvalOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ id: string; data: EvalRunDetail } | null>(null);
  const [scope, setScope] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Scores");
  const confirm = useConfirm();

  const load = useCallback(
    () =>
      api.evals().then(
        (d) => {
          setData(d);
          setError(null);
        },
        (e: unknown) => setError(message(e)),
      ),
    [],
  );
  useEffect(() => void load(), [load, refreshKey]);

  const active = data?.runs.find((r) => r.status === "running");
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [active?.id, load]);

  // Shown: the run picked in the history, else the last full one, else the newest.
  const run = data?.runs.find((r) => r.id === picked) ?? latestFull(data?.runs ?? []) ?? data?.runs[0];
  useEffect(() => {
    if (!run) return;
    let stale = false;
    api.evalRun(run.id).then(
      (d) => !stale && setDetail({ id: run.id, data: d }),
      (e: unknown) => !stale && setError(message(e)),
    );
    return () => {
      stale = true;
    };
  }, [run?.id, run?.done, run?.phase, run?.status]);

  if (!data) {
    return error ? <Callout>{error}</Callout> : <Skeleton className="h-72 w-full !rounded-xl" />;
  }

  const start = async () => {
    const what = scope ? `the ${scope} tasks` : "all tasks";
    const ok = await confirm({
      title: `Run ${what}?`,
      description: `${data.model} runs on this computer and uses about 7 GB of memory${scope ? "" : " for around 25 minutes"}. Chats on the local model are slower meanwhile, and they affect the speed score.`,
      confirm: "Run evals",
    });
    if (!ok) return;
    setBusy(true);
    try {
      const { id } = await api.startEval(scope || null);
      setPicked(id);
      await load();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const stop = async (id: string) => {
    setBusy(true);
    try {
      await api.stopEval(id);
      await load();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const shown = run && detail?.id === run.id ? detail.data : null;
  // The saved summary has the weights of its time and the verdict; older ones lack newer fields.
  const scores: EvalScores | null = run?.summary?.performance ? (run.summary as EvalScores) : (shown?.scores ?? null);

  return (
    <div className="space-y-8" data-testid="evals">
      <div className="flex flex-wrap items-center gap-3">
        <p className="min-w-0 flex-1 basis-72 text-[13px] text-fg-muted">
          Real tasks checked against known results. Always runs on the local Ollama model <span className="font-mono text-[12.5px] text-fg">{data.model}</span>.
        </p>
        <select
          aria-label="Which tasks to run"
          value={scope}
          onChange={(e) => setScope(e.target.value)}
          disabled={!!active}
          className="h-[30px] rounded-lg border border-border bg-surface-1 px-2 text-[13px] text-fg disabled:opacity-50"
        >
          <option value="">All tasks ({data.categories.reduce((n, c) => n + c.tasks, 0)})</option>
          {data.categories.map((c) => (
            <option key={c.name} value={c.name}>
              {c.name} ({c.tasks})
            </option>
          ))}
        </select>
        {active ? (
          <Button onClick={() => void stop(active.id)} disabled={busy || active.stop_requested}>
            <Square size={12} aria-hidden /> {active.stop_requested ? "Stopping…" : "Stop"}
          </Button>
        ) : (
          <Button variant="primary" onClick={() => void start()} disabled={busy || data.blocker !== null}>
            {busy ? <Spinner /> : <Play size={12} aria-hidden />} Run evals
          </Button>
        )}
      </div>
      {error && <Callout>{error}</Callout>}
      {data.blocker && <Callout tone="info">{data.blocker}</Callout>}
      {active && <Progress run={active} shown={run?.id === active.id} onShow={() => setPicked(active.id)} />}

      {!run ? (
        <EmptyState icon={<FlaskConical size={16} />} title="No eval runs yet">
          Run the evals to see scores for each metric, kind of task and single task.
        </EmptyState>
      ) : (
        <>
          <Headline run={run} scores={scores} />
          {run.error && run.status !== "stopped" && <Callout>{run.error}</Callout>}
          <div className="flex gap-1 border-b border-border" role="tablist" aria-label="Eval details">
            {TABS.map((t) => (
              <button
                key={t}
                type="button"
                role="tab"
                aria-selected={tab === t}
                onClick={() => setTab(t)}
                className={`-mb-px border-b-2 px-3 py-2 text-[13px] transition-colors ${tab === t ? "border-accent font-medium text-fg" : "border-transparent text-fg-subtle hover:text-fg"}`}
              >
                {t}
              </button>
            ))}
          </div>
          {tab === "Runs" ? (
            <>
              <Setup run={run} />
              <History runs={data.runs} selected={run.id} onPick={setPicked} />
            </>
          ) : !shown || !scores ? (
            <Skeleton className="h-72 w-full !rounded-xl" />
          ) : scores.total === 0 ? (
            <p className="text-[13.5px] text-fg-subtle">No task has finished in this run.</p>
          ) : tab === "Scores" ? (
            <>
              <MetricCards scores={scores} trend={data.trend ?? []} detail={shown} waiting={run.status === "running"} />
              <Trend trend={data.trend ?? []} days={days} metrics={scores.metrics} onPick={setPicked} />
              <div className="grid gap-x-10 gap-y-8 lg:grid-cols-2">
                <Lost scores={scores} />
                <Categories scores={scores} />
              </div>
              <Changes detail={shown} />
              <Weights scores={scores} />
            </>
          ) : tab === "Tasks" ? (
            <>
              <Heatmap key={run.id} results={shown.results} metrics={scores.metrics} />
              <Tasks key={`${run.id}-list`} results={shown.results} metrics={scores.metrics} />
            </>
          ) : (
            <Performance scores={scores} results={shown.results} />
          )}
        </>
      )}
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <section className="min-w-0">
      <h3 className="text-[13.5px] font-semibold text-fg">{title}</h3>
      {hint && <p className="text-[12.5px] text-fg-subtle">{hint}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}

function Progress({ run, shown, onShow }: { run: EvalRun; shown: boolean; onShow: () => void }) {
  return (
    <div className="rounded-xl border border-border bg-surface-1 px-4 py-3" role="status">
      <div className="flex items-center justify-between gap-3 text-[13px]">
        <span className="flex min-w-0 items-center gap-2 text-fg">
          <Spinner /> <span className="truncate">{run.phase ?? "Starting"}</span>
        </span>
        <span className="flex shrink-0 items-center gap-3 text-fg-subtle tabular-nums">
          {run.done} of {run.planned} tasks
          {!shown && (
            <button type="button" onClick={onShow} className="text-accent-fg hover:underline">
              Show its scores so far
            </button>
          )}
        </span>
      </div>
      <Bar value={run.done / Math.max(1, run.planned)} className="mt-2.5" />
    </div>
  );
}

function VerdictBadge({ run }: { run: EvalRun }) {
  const verdict = run.summary?.verdict;
  if (verdict === "pass")
    return (
      <Badge tone="ok">
        <Check size={11} aria-hidden /> Passed
      </Badge>
    );
  if (verdict === "fail")
    return (
      <Badge tone="danger">
        <X size={11} aria-hidden /> Below requirement
      </Badge>
    );
  return <Badge>{run.status === "completed" ? "Partial run" : STATUS[run.status]}</Badge>;
}

function Headline({ run, scores }: { run: EvalRun; scores: EvalScores | null }) {
  const p = scores?.performance;
  const missed = scores?.metrics.filter((m) => m.met === false) ?? [];
  // What an answer said that its tools didn't: the groundedness judge's misses.
  const grounded = scores?.metrics.find((m) => m.key === "groundedness");
  return (
    <section className="grid grid-cols-2 gap-3 lg:grid-cols-[1.5fr_1fr_1fr_1fr]">
      <div className="col-span-2 rounded-2xl bg-surface-1 p-5 lg:col-span-1 lg:row-span-2">
        <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-fg-subtle">
          Overall score {run.status === "running" ? "so far" : ""} <VerdictBadge run={run} />
        </div>
        <div className="mt-2 text-[52px] leading-none font-semibold tracking-[-0.04em] text-fg">{pct(run.summary?.overall ?? scores?.overall)}</div>
        <p className="mt-3 text-[12.5px] text-fg-muted">
          {!run.is_full
            ? "Only a run of all tasks can pass or fail."
            : missed.length
              ? `Under the minimum: ${missed.map((m) => m.name.toLowerCase()).join(", ")}.`
              : `A run passes at ${whole(scores?.required_overall ?? 0.9)} with every metric at its minimum.`}
        </p>
        <p className="mt-1 text-[12px] text-fg-subtle">
          {when(run.started_at)} · {run.source === "cli" ? "command line" : "this page"} · {run.model}
        </p>
      </div>
      <Tile
        label="Tasks passed"
        value={scores ? `${scores.passed} of ${scores.total}` : "–"}
        sub={scores?.pass_range ? `true rate likely ${whole(scores.pass_range[0])} to ${whole(scores.pass_range[1])}` : ""}
        title="95% Wilson interval: with this many tasks, the real pass rate could be anywhere in this range"
      />
      <Tile label="Metrics at minimum" value={scores ? `${scores.metrics.filter((m) => m.met).length} of ${scores.metrics.length}` : "–"} sub={scores ? `${scores.metrics.filter((m) => m.score === null).length} not measured` : ""} />
      <Tile label="Fully grounded" value={grounded?.tasks ? `${grounded.perfect} of ${grounded.tasks}` : "–"} sub="answers backed by their tools" />
      <Tile label="Time per task" value={secs(p?.p50_s)} sub={`median · p95 ${secs(p?.p95_s)}`} />
      <Tile label="Tool errors" value={p ? `${p.tool_errors} of ${p.tool_calls}` : "–"} sub="tool calls that failed" />
      <Tile label="Writing speed" value={p?.model?.tokens_per_s ? `${p.model.tokens_per_s} tok/s` : "–"} sub={p?.model ? `${num(p.model.input_tokens + p.model.output_tokens)} tokens in all` : "not recorded"} />
    </section>
  );
}

function Tile({ label, value, sub, title }: { label: string; value: string; sub: string; title?: string }) {
  return (
    <div className="rounded-2xl bg-surface-1 p-4" title={title}>
      <div className="text-[12.5px] text-fg-subtle">{label}</div>
      <div className="mt-1 text-[17px] font-semibold tracking-[-0.02em] text-fg">{value}</div>
      <div className="mt-0.5 text-[12px] text-fg-subtle">{sub}</div>
    </div>
  );
}

/** A share from 0 to 1, with a tick at the required minimum. */
function Bar({ value, required, className = "" }: { value: number; required?: number; className?: string }) {
  return (
    <span className={`relative block h-2 rounded-r bg-surface-3 ${className}`} aria-hidden>
      <span className="block h-full rounded-r bg-[#257de0] transition-[width] duration-300 dark:bg-[#338ced]" style={{ width: `${Math.min(1, value) * 100}%` }} />
      {required !== undefined && <span className="absolute -inset-y-1 w-0.5 bg-fg ring-1 ring-bg" style={{ left: `calc(${required * 100}% - 1px)` }} />}
    </span>
  );
}

function Delta({ now, before, unit = "points" }: { now: number; before: number; unit?: string }) {
  const change = (now - before) * 100;
  if (Math.abs(change) < 0.05) return <span className="text-fg-subtle">no change</span>;
  return (
    <span className={`inline-flex items-center gap-0.5 ${change > 0 ? "text-ok" : "text-danger"}`}>
      {change > 0 ? <ArrowUp size={11} aria-label="up" /> : <ArrowDown size={11} aria-label="down" />}
      {Math.abs(change).toFixed(1)} {unit}
    </span>
  );
}

/** One card per metric: its score against the minimum and the full run before. */
function MetricCards({ scores, trend, detail, waiting }: { scores: EvalScores; trend: EvalTrendPoint[]; detail: EvalRunDetail; waiting: boolean }) {
  const earlier = trend.find((r) => r.id === detail.previous?.id);
  return (
    <div className="space-y-6">
      {GROUPS.map((group) => (
        <Section key={group} title={group} hint={group === "Answer quality" ? "The tick on a bar is the required minimum. The arrow compares with the full run before." : undefined}>
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {scores.metrics
              .filter((m) => m.group === group)
              .map((m) => {
                const last = earlier?.scores[m.key];
                return (
                  <li key={m.key} className="flex flex-col rounded-2xl bg-surface-1 p-4">
                    <div className="flex items-center justify-between gap-2 text-[13px]">
                      <span className="font-medium text-fg">{m.name}</span>
                      {m.met === true && <Check size={14} className="text-ok" aria-label="at its minimum" />}
                      {m.met === false && (
                        <span className="inline-flex items-center gap-1 text-[12px] text-danger">
                          <TriangleAlert size={13} aria-hidden /> below {whole(m.required)}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex items-baseline gap-2">
                      <span className="text-[24px] font-semibold tracking-[-0.03em] text-fg">{pct(m.score)}</span>
                      {m.score !== null && last != null && (
                        <span className="text-[12px]">
                          <Delta now={m.score} before={last} />
                        </span>
                      )}
                    </div>
                    {m.score !== null && <Bar value={m.score} required={m.required} className="my-2" />}
                    <p className="flex-1 text-[12px] text-fg-subtle">{m.measures}</p>
                    <p className="mt-2 text-[12px] text-fg-muted">
                      {m.tasks
                        ? `${m.perfect} of ${m.tasks} tasks at 100%`
                        : m.judge_check
                          ? waiting
                            ? "Judged once all tasks are done"
                            : "Not measured: this run is from before the metric was added, or was stopped early"
                          : "Not measured: no task in this run needs it"}
                    </p>
                  </li>
                );
              })}
          </ul>
        </Section>
      ))}
    </div>
  );
}

const inRange = (trend: EvalTrendPoint[], days: number) => trend.filter((t) => Date.now() - new Date(t.started_at).getTime() <= days * 86_400_000);

interface Bucket {
  label: string;
  title: string;
  runs: EvalTrendPoint[];
}

/** The range cut into hours (24h) or days, in local time, each with the full runs started in it. */
function buckets(trend: EvalTrendPoint[], days: number): Bucket[] {
  const hourly = days <= 1;
  const floor = (d: Date) => {
    const t = new Date(d);
    if (hourly) t.setMinutes(0, 0, 0);
    else t.setHours(0, 0, 0, 0);
    return t;
  };
  const runs = inRange(trend, days);
  const out: Bucket[] = [];
  const now = floor(new Date());
  for (let i = hourly ? 24 : days; i >= 0; i--) {
    const t = new Date(now);
    if (hourly) t.setHours(t.getHours() - i);
    else t.setDate(t.getDate() - i);
    out.push({
      label: hourly ? t.toLocaleTimeString([], { hour: "numeric" }) : t.toLocaleDateString([], { month: "short", day: "numeric" }),
      title: hourly ? t.toLocaleString([], { month: "short", day: "numeric", hour: "numeric" }) : t.toLocaleDateString([], { dateStyle: "medium" }),
      runs: runs.filter((r) => floor(new Date(r.started_at)).getTime() === t.getTime()),
    });
  }
  return out;
}

/** How every metric moved in the chosen range: hour by hour for 24h, day by day otherwise. */
function Trend({ trend, days, metrics, onPick }: { trend: EvalTrendPoint[]; days: number; metrics: EvalMetricScore[]; onPick: (id: string) => void }) {
  const [key, setKey] = useState("all");
  const cut = useMemo(() => buckets(trend, days), [trend, days]);
  const runs = inRange(trend, days);
  const lines = [{ key: "overall", name: "Overall", required: 0.9 }, ...metrics];
  const shown = lines.filter((m) => key === "all" || key === m.key);
  const of = (r: EvalTrendPoint, k: string) => (k === "overall" ? r.overall : (r.scores[k] ?? null));
  const per = days <= 1 ? "hour" : "day";
  const chart = (m: (typeof lines)[number], small: boolean) => {
    const known = runs.map((r) => of(r, m.key)).filter((v): v is number => v !== null);
    // Zoomed in when every score is high, so that a change shows; the axis says so.
    const min = Math.min(...known, m.required) >= 0.6 ? 0.5 : 0;
    return (
      <div key={m.key} className={small ? "min-w-0 rounded-2xl bg-surface-1 p-4" : ""}>
        <div className="mb-2 flex items-baseline justify-between gap-2 text-[13px]">
          <span className="font-medium text-fg">{m.name}</span>
          <span className="text-[12px] text-fg-subtle">
            {known.length === 0 ? (
              "not measured in this range"
            ) : known.length === 1 ? (
              `${pct(known[0])} · one run`
            ) : (
              <span className="inline-flex items-center gap-1.5">
                {pct(known[0])} → {pct(known.at(-1))} <Delta now={known.at(-1)!} before={known[0]!} />
              </span>
            )}
          </span>
        </div>
        <LineChart
          connect
          label={`${m.name} per ${per}: ${known.map((v) => pct(v)).join(", ") || "no runs"}`}
          names={[m.name]}
          height={small ? 84 : 190}
          min={min}
          max={1}
          format={whole}
          required={m.required}
          points={cut.map((b) => {
            const values = b.runs.map((r) => of(r, m.key)).filter((v): v is number => v !== null);
            return {
              label: b.label,
              title: b.title,
              values: [values.length ? values.reduce((x, y) => x + y, 0) / values.length : null],
              note: (
                <div className="text-fg-subtle">
                  {values.length > 1 ? `average of ${values.length} runs` : b.runs[0] ? `${b.runs[0].passed}/${b.runs[0].total} tasks passed` : ""}
                </div>
              ),
            };
          })}
          onPick={(i) => {
            const last = cut[i]?.runs.at(-1);
            if (last) onPick(last.id);
          }}
        />
      </div>
    );
  };
  return (
    <Section
      title={`Scores per ${per}`}
      hint={`Full runs in the last ${days <= 1 ? "24 hours" : `${days} days`}: change the range at the top of the page. Click a point to open its run.`}
    >
      {runs.length === 0 ? (
        <p className="text-[13px] text-fg-subtle">No full run in this range. Pick a longer range, or run the evals.</p>
      ) : (
        <>
          <div className="mb-3 flex flex-wrap gap-1" role="group" aria-label="Metric in the chart">
            {[{ key: "all", name: "All metrics" }, ...lines].map((m) => (
              <button
                key={m.key}
                type="button"
                aria-pressed={key === m.key}
                onClick={() => setKey(m.key)}
                className={`h-7 rounded-lg px-2.5 text-[12.5px] transition-colors ${key === m.key ? "bg-surface-3 font-medium text-fg" : "text-fg-muted hover:bg-surface-2 hover:text-fg"}`}
              >
                {m.name}
              </button>
            ))}
          </div>
          {key === "all" ? <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{shown.map((m) => chart(m, true))}</div> : chart(shown[0]!, false)}
        </>
      )}
    </Section>
  );
}

function Lost({ scores }: { scores: EvalScores }) {
  const measured = scores.metrics.filter((m) => m.score !== null).reduce((n, m) => n + m.weight, 0);
  const lost = scores.metrics
    .filter((m) => m.score !== null)
    .map((m) => ({ name: m.name, points: ((1 - m.score!) * m.weight * 100) / measured }))
    .filter((m) => m.points >= 0.05)
    .sort((a, b) => b.points - a.points);
  const max = Math.max(1, ...lost.map((m) => m.points));
  return (
    <Section title="Where points are lost" hint="Points missing from 100, by metric: what to improve first.">
      {lost.length === 0 ? (
        <p className="text-[13px] text-fg-subtle">None: every metric is at 100%.</p>
      ) : (
        <ul className="space-y-2.5">
          {lost.map((m) => (
            <li key={m.name} className="grid grid-cols-[8.5rem_1fr_2.5rem] items-center gap-3 text-[13px]">
              <span className="text-fg-muted">{m.name}</span>
              <span className="h-2">
                <span className="block h-full rounded-r bg-[#257de0] dark:bg-[#338ced]" style={{ width: `${(m.points / max) * 100}%` }} />
              </span>
              <span className="text-right text-fg tabular-nums">{m.points.toFixed(1)}</span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function Categories({ scores }: { scores: EvalScores }) {
  return (
    <Section title="Accuracy by kind of task" hint="Share of tasks that passed their check, and their median time.">
      <ul className="space-y-2.5">
        {scores.categories.map((c) => (
          <li key={c.name} className="grid grid-cols-[8.5rem_1fr_2.75rem_3.5rem] items-center gap-3 text-[13px]" title={`${c.passed} of ${c.total} tasks`}>
            <span className="text-fg-muted">{c.name}</span>
            <Bar value={c.passed / c.total} />
            <span className="text-right text-fg tabular-nums">{whole(c.passed / c.total)}</span>
            <span className="text-right text-fg-subtle tabular-nums">{secs(c.seconds_p50)}</span>
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** What moved since the full run before: the first thing to read after a change to the agent. */
function Changes({ detail }: { detail: EvalRunDetail }) {
  const before = detail.previous;
  if (!before) return null;
  const pairs = detail.results.filter((r) => r.attempt === 1 && before.tasks[r.task]).map((r) => ({ r, old: before.tasks[r.task]! }));
  const broke = pairs.filter(({ r, old }) => old.passed && !r.passed);
  const fixed = pairs.filter(({ r, old }) => !old.passed && r.passed);
  const pace = pairs.map(({ r, old }) => ({ task: r.task, by: r.seconds - old.seconds })).sort((a, b) => b.by - a.by);
  const list = (items: string[]) => (items.length ? items.map((t) => <code key={t} className="mr-1.5 font-mono text-[12px] text-fg">{t}</code>) : <span className="text-fg-subtle">None</span>);
  const total = pace.reduce((n, p) => n + p.by, 0);
  return (
    <Section title="Changes since the full run before" hint={`Compared with ${when(before.started_at)}, on the same tasks.`}>
      <dl className="grid gap-x-6 gap-y-2 text-[13px] sm:grid-cols-[10rem_1fr]">
        <dt className="text-fg-muted">Newly failing</dt>
        <dd>{list(broke.map((p) => p.r.task))}</dd>
        <dt className="text-fg-muted">Newly passing</dt>
        <dd>{list(fixed.map((p) => p.r.task))}</dd>
        <dt className="text-fg-muted">Total time</dt>
        <dd className="text-fg">
          {secs(Math.abs(total))} {total >= 0 ? "slower" : "faster"}
        </dd>
        <dt className="text-fg-muted">Slowed the most</dt>
        <dd>{pace[0] && pace[0].by > 1 ? <>{list([pace[0].task])} <span className="text-fg-subtle">+{pace[0].by.toFixed(1)} s</span></> : list([])}</dd>
        <dt className="text-fg-muted">Sped up the most</dt>
        <dd>{pace.length && pace.at(-1)!.by < -1 ? <>{list([pace.at(-1)!.task])} <span className="text-fg-subtle">−{Math.abs(pace.at(-1)!.by).toFixed(1)} s</span></> : list([])}</dd>
      </dl>
    </Section>
  );
}

function Weights({ scores }: { scores: EvalScores }) {
  const measured = scores.metrics.filter((m) => m.score !== null).reduce((n, m) => n + m.weight, 0);
  return (
    <Section
      title="How the score is made"
      hint={`Each score × its weight, added up.${measured < 100 ? ` ${100 - measured}% of the weight isn't measured here, so the other metrics share it.` : ""}`}
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-[13px] tabular-nums">
          <thead>
            <tr className="text-[12.5px] text-fg-subtle [&>th]:py-1 [&>th]:text-right [&>th]:font-medium">
              <th className="!text-left">Metric</th>
              <th className="!text-left">Measured by</th>
              <th>Weight</th>
              <th>Score</th>
              <th>Required</th>
              <th>Lowest task</th>
              <th>Tasks</th>
              <th>Points</th>
            </tr>
          </thead>
          <tbody>
            {scores.metrics.map((m) => (
              <tr key={m.key} className="border-t border-border [&>td]:py-2 [&>td]:text-right">
                <td className="!text-left text-fg">{m.name}</td>
                <td className="!text-left text-fg-subtle">
                  {m.method}
                  {m.judge_check && `, right on ${m.judge_check[0]} of ${m.judge_check[1]} test answers`}
                </td>
                <td>{m.weight}%</td>
                <td className="font-medium text-fg">{pct(m.score)}</td>
                <td>{whole(m.required)}</td>
                <td>{pct(m.lowest)}</td>
                <td>{m.tasks}</td>
                <td>{m.score === null ? "–" : ((m.score * m.weight * 100) / measured).toFixed(1)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t border-border-strong font-medium text-fg [&>td]:py-2 [&>td]:text-right">
              <td className="!text-left" colSpan={2}>
                Overall
              </td>
              <td>100%</td>
              <td>{pct(scores.overall)}</td>
              <td>{whole(scores.required_overall)}</td>
              <td />
              <td />
              <td>{scores.overall === null ? "–" : (scores.overall * 100).toFixed(1)}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <p className="mt-2 text-[12.5px] text-fg-subtle">
        The judge is the same small local model that is tested, so read relevance, completeness, tone and groundedness as good hints, not proof. The other metrics are exact.
      </p>
    </Section>
  );
}

const cellTone = (score: number, required: number) =>
  score >= 1 ? "bg-surface-2 text-fg-subtle" : score >= required ? "bg-surface-3 text-fg" : score >= 0.5 ? "bg-warn-soft font-medium text-warn" : "bg-danger-soft font-medium text-danger";

function Heatmap({ results, metrics }: { results: EvalResult[]; metrics: EvalMetricScore[] }) {
  const [weak, setWeak] = useState(false);
  const rows = weak ? results.filter((r) => metrics.some((m) => (r.scores[m.key] ?? 1) < m.required)) : results;
  return (
    <Section title="Every task by every metric" hint="Colour marks scores under a metric's minimum: amber from 50%, red below. A dot means the metric doesn't apply. Hover a judged score for the judge's reason.">
      <label className="mb-2 flex w-fit cursor-pointer items-center gap-2 text-[12.5px] text-fg-muted select-none">
        <input type="checkbox" className="accent-[var(--c-accent)]" checked={weak} onChange={(e) => setWeak(e.target.checked)} /> Only tasks with a low score
      </label>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[820px] border-separate border-spacing-[2px] text-[12px] tabular-nums">
          <thead>
            <tr className="align-bottom text-fg-subtle">
              <th className="pb-1 text-left font-medium">Task</th>
              {metrics.map((m) => (
                <th key={m.key} className="w-[4.4rem] pb-1 text-center leading-tight font-medium">
                  {m.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.task}-${r.attempt}`}>
                <th scope="row" className="pr-2 text-left font-mono font-normal text-fg">
                  {r.task}
                  {r.attempt > 1 && ` #${r.attempt}`}
                </th>
                {metrics.map((m) => {
                  const v = r.scores[m.key];
                  return (
                    <td
                      key={m.key}
                      title={v === undefined ? `${r.task}: ${m.name} doesn't apply` : `${r.task} · ${m.name} ${pct(v)}${m.key === "speed" ? ` (${secs(r.seconds)})` : ""}${r.reasons[m.key] ? `\n${r.reasons[m.key]}` : ""}`}
                      className={`h-6 rounded text-center ${v === undefined ? "text-fg-subtle" : cellTone(v, m.required)}`}
                    >
                      {v === undefined ? "·" : Math.round(v * 100)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <p className="text-[13px] text-fg-subtle">No task is under a minimum.</p>}
      </div>
    </Section>
  );
}

function Tasks({ results, metrics }: { results: EvalResult[]; metrics: EvalMetricScore[] }) {
  const failed = results.filter((r) => !r.passed).length;
  const [onlyFailed, setOnlyFailed] = useState(false);
  const list = useMemo(() => (onlyFailed ? results.filter((r) => !r.passed) : results), [results, onlyFailed]);
  return (
    <Section title="Answers and steps" hint="Open a task for its answer, every score, the judge's reasons and the tool calls.">
      {failed > 0 && (
        <label className="mb-2 flex w-fit cursor-pointer items-center gap-2 text-[12.5px] text-fg-muted select-none">
          <input type="checkbox" className="accent-[var(--c-accent)]" checked={onlyFailed} onChange={(e) => setOnlyFailed(e.target.checked)} /> Only failed ({failed})
        </label>
      )}
      <ul className="divide-y divide-border border-y border-border">
        {list.map((r) => (
          <li key={`${r.task}-${r.attempt}`}>
            <TaskRow r={r} metrics={metrics} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

function TaskRow({ r, metrics }: { r: EvalResult; metrics: EvalMetricScore[] }) {
  // A right answer can still be weak: made up, drifting off, or with failing tools.
  const weak = metrics.filter((m) => m.key !== "speed" && (r.scores[m.key] ?? 1) < 1);
  const t = r.timing;
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-3 py-2.5 text-[13px] [&::-webkit-details-marker]:hidden">
        <ChevronRight size={13} className="shrink-0 text-fg-subtle transition-transform group-open:rotate-90" aria-hidden />
        {r.passed ? (
          <Badge tone="ok">
            <Check size={11} aria-hidden /> Passed
          </Badge>
        ) : (
          <Badge tone="danger">
            <X size={11} aria-hidden /> Failed
          </Badge>
        )}
        <span className="min-w-0 flex-1 truncate">
          <span className="font-mono text-[12.5px] text-fg">
            {r.task}
            {r.attempt > 1 && ` #${r.attempt}`}
          </span>
          <span className="ml-2 text-fg-subtle">{r.failures.length ? r.failures.join("; ") : r.request}</span>
        </span>
        {r.passed && weak.length > 0 && (
          <span className="hidden shrink-0 items-center gap-1 text-[12.5px] text-warn sm:inline-flex">
            <TriangleAlert size={12} aria-hidden /> {weak[0]!.name} {pct(r.scores[weak[0]!.key])}
            {weak.length > 1 && ` +${weak.length - 1}`}
          </span>
        )}
        <span className="w-14 shrink-0 text-right text-fg-muted tabular-nums">{secs(r.seconds)}</span>
      </summary>
      <div className="space-y-3 pb-4 pl-6 text-[13px]">
        {r.failures.length > 0 && <Field label="Why it failed">{r.failures.join("\n")}</Field>}
        <Field label="Request">{r.request}</Field>
        <Field label="Answer">{r.answer || "(no answer)"}</Field>
        <div>
          <div className="text-[12px] text-fg-subtle">Scores</div>
          <ul className="mt-0.5 space-y-0.5">
            {metrics
              .filter((m) => m.key in r.scores)
              .map((m) => (
                <li key={m.key} className="grid grid-cols-[8rem_3.5rem_1fr] gap-2">
                  <span className="text-fg-muted">{m.name}</span>
                  <span className="text-right font-medium text-fg tabular-nums">{pct(r.scores[m.key])}</span>
                  {/* the judge sometimes gives only its rating again */}
                  <span className="text-fg-subtle">{r.reasons[m.key]?.includes(" ") ? r.reasons[m.key] : ""}</span>
                </li>
              ))}
          </ul>
        </div>
        <Field label="Work">
          {`${r.tool_calls} tool ${r.tool_calls === 1 ? "call" : "calls"}, ${r.tool_errors} failed` + (t.llm_calls ? ` · ${t.llm_calls} model calls · ${num(t.input_tokens)} tokens read, ${num(t.output_tokens)} written` : "")}
        </Field>
        {r.trace.length > 0 && (
          <div>
            <div className="text-[12px] text-fg-subtle">Steps</div>
            <pre className="mt-1 max-h-72 overflow-auto rounded-lg bg-surface-2 p-3 font-mono text-[11.5px] leading-relaxed whitespace-pre-wrap text-fg-muted">{r.trace.join("\n")}</pre>
          </div>
        )}
      </div>
    </details>
  );
}

function Field({ label, children }: { label: string; children: string }) {
  return (
    <div>
      <div className="text-[12px] text-fg-subtle">{label}</div>
      <p className="mt-0.5 break-words whitespace-pre-wrap text-fg">{children}</p>
    </div>
  );
}

/** Model time by phase, and what is left of the task's time: tools and everything else. */
const PHASES = SEGMENTS.filter((s) => s.key !== "other").map((s) => (s.key === "tools" ? { ...s, label: "Tools and the rest" } : s));

function Performance({ scores, results }: { scores: EvalScores; results: EvalResult[] }) {
  const p = scores.performance;
  const m = p.model;
  const rows = results
    .filter((r) => r.timing.llm_ms)
    .map((r) => {
      const load = (r.timing.load_ms ?? 0) / 1000;
      const prompt = (r.timing.prompt_ms ?? 0) / 1000;
      const gen = (r.timing.gen_ms ?? 0) / 1000;
      return {
        name: r.attempt > 1 ? `${r.task} #${r.attempt}` : r.task,
        total: r.seconds,
        parts: { load, prompt, gen, tools: Math.max(0, r.seconds - load - prompt - gen) },
        note: `${r.timing.llm_calls} model calls, ${r.tool_calls} tool calls`,
      };
    })
    .sort((a, b) => b.total - a.total);
  return (
    <>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Tile label="Median time" value={secs(p.p50_s)} sub="half the tasks are faster" />
        <Tile label="p90 time" value={secs(p.p90_s)} sub="9 of 10 are faster" />
        <Tile label="p95 time" value={secs(p.p95_s)} sub="19 of 20 are faster" />
        <Tile label="Slowest task" value={secs(p.max_s)} sub={`${secs(p.total_s)} for all tasks`} />
        {m && (
          <>
            <Tile label="Model calls" value={num(m.llm_calls)} sub={`${(m.llm_calls / scores.total).toFixed(1)} per task`} />
            <Tile label="Tokens read" value={num(m.input_tokens)} sub={`${num(Math.round(m.input_tokens / Math.max(1, m.llm_calls)))} per call`} />
            <Tile label="Tokens written" value={num(m.output_tokens)} sub={`${num(Math.round(m.output_tokens / Math.max(1, m.llm_calls)))} per call`} />
            <Tile label="Writing speed" value={m.tokens_per_s ? `${m.tokens_per_s} tok/s` : "–"} sub={`${secs(m.gen_ms / 1000)} spent writing`} />
          </>
        )}
      </div>
      <Section title="Where each task's time goes" hint="Slowest first. Hover a row for the exact times.">
        {rows.length ? (
          <StackedRows rows={rows} segments={PHASES} format={secs} label="Time per task by phase" />
        ) : (
          <p className="text-[13px] text-fg-subtle">This run didn't record model time. New runs do.</p>
        )}
      </Section>
    </>
  );
}

const SETUP: Record<string, string> = {
  commit: "Code version",
  uncommitted_changes: "Uncommitted changes",
  hugo: "Hugo version",
  ollama: "Ollama version",
  model_digest: "Model file",
  quantization: "Quantization",
  context_tokens: "Context window",
  temperature: "Temperature",
  embedding_model: "Embedding model",
  planner: "Planner",
  self_check: "Self-check",
  machine: "Machine",
};

function Setup({ run }: { run: EvalRun }) {
  const known = Object.entries(SETUP).filter(([k]) => run.setup[k] !== undefined && run.setup[k] !== null);
  return (
    <Section title="Setup of the shown run" hint="Two runs compare fairly only when these match, or when the difference is what you test.">
      {known.length ? (
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-[13px] sm:grid-cols-4">
          <div>
            <dt className="text-[12px] text-fg-subtle">Model</dt>
            <dd className="text-fg">{run.model}</dd>
          </div>
          {known.map(([k, label]) => {
            const v = run.setup[k];
            return (
              <div key={k}>
                <dt className="text-[12px] text-fg-subtle">{label}</dt>
                <dd className="break-words text-fg">{typeof v === "boolean" ? (v ? "Yes" : "No") : typeof v === "number" ? num(v) : v}</dd>
              </div>
            );
          })}
        </dl>
      ) : (
        <p className="text-[13px] text-fg-subtle">This run didn't record its setup. New runs do.</p>
      )}
    </Section>
  );
}

function History({ runs, selected, onPick }: { runs: EvalRun[]; selected: string; onPick: (id: string) => void }) {
  return (
    <Section title="All runs" hint={`The last ${runs.length === 1 ? "run" : `${runs.length} runs`}. Pick one to see its scores.`}>
      <ul className="divide-y divide-border border-y border-border text-[13px]">
        {runs.map((r) => (
          <li key={r.id}>
            <button
              type="button"
              onClick={() => onPick(r.id)}
              aria-pressed={selected === r.id}
              className={`grid w-full grid-cols-[8.5rem_1fr_4rem] items-center gap-3 px-2 py-2 text-left transition-colors hover:bg-surface-2 sm:grid-cols-[8.5rem_10rem_1fr_4rem_5rem] ${selected === r.id ? "bg-surface-2" : ""}`}
            >
              <span className="text-fg">{when(r.started_at)}</span>
              <span>
                <VerdictBadge run={r} />
              </span>
              <span className="hidden text-fg-subtle sm:block">
                {r.source === "cli" ? "Command line" : "This page"}
                {r.setup.commit ? ` · ${String(r.setup.commit)}${r.setup.uncommitted_changes ? " + changes" : ""}` : ""}
              </span>
              <span className="text-right font-medium text-fg tabular-nums">{pct(r.summary?.overall)}</span>
              <span className="hidden text-right text-fg-subtle tabular-nums sm:block">{r.summary ? `${r.summary.passed}/${r.summary.total}` : `${r.done}/${r.planned}`}</span>
            </button>
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** On the Overview tab: the latest full run in one glance. */
export function EvalGlance({ onOpen }: { onOpen: () => void }) {
  const [run, setRun] = useState<EvalRun | null>(null);
  useEffect(() => {
    // Only an extra here: without it the overview still works.
    api.evals().then((d) => setRun(latestFull(d.runs) ?? null), () => {});
  }, []);
  if (!run?.summary) return null;
  const metrics = (run.summary.metrics as EvalMetricScore[]).filter((m) => m.score !== null);
  return (
    <section>
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-[13.5px] font-semibold text-fg">Quality (latest evals)</h3>
        <button type="button" onClick={onOpen} className="text-[12.5px] text-accent-fg hover:underline">
          Open evals
        </button>
      </div>
      <div className="mt-3 grid gap-x-8 gap-y-4 rounded-2xl bg-surface-1 p-4 sm:grid-cols-[11rem_1fr]">
        <div>
          <div className="text-[28px] leading-tight font-semibold tracking-[-0.03em] text-fg">{pct(run.summary.overall)}</div>
          <div className="mt-1">
            <VerdictBadge run={run} />
          </div>
          <div className="mt-2 text-[12px] text-fg-subtle">
            {run.summary.passed} of {run.summary.total} tasks · {when(run.started_at)}
          </div>
        </div>
        <ul className="grid content-start gap-x-8 gap-y-2 sm:grid-cols-2">
          {metrics.map((m) => (
            <li key={m.key} className="grid grid-cols-[7.5rem_1fr_3rem] items-center gap-2.5 text-[12.5px]">
              <span className="text-fg-muted">{m.name}</span>
              <Bar value={m.score!} required={m.required} />
              <span className="text-right text-fg tabular-nums">{whole(m.score!)}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
