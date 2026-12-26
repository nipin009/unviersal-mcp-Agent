import { AlertTriangle, CheckCircle2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { MetricsOverview, TimelinePoint } from "../api/types";
import { ConversationsView } from "./ConversationsView";
import { LineChart } from "./charts";
import { EvalGlance, EvalsView } from "./EvalsView";
import { TimeBreakdown } from "./TimeBreakdown";
import { MobileMenuButton } from "../components/shell/ShellContext";
import { Badge, IconButton, ServerTile, Skeleton, Spinner } from "../components/ui";
import { serverName } from "../lib/serverMeta";

const RANGES = [
  { days: 1, label: "24h" },
  { days: 7, label: "7d" },
  { days: 30, label: "30d" },
];

const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60_000).toFixed(1)} min`;
const fmtNum = (n: number | null | undefined) => (n == null ? "–" : n.toLocaleString());
const fmtCompact = (n: number) => n.toLocaleString([], { notation: "compact", maximumFractionDigits: 1 });
const fmtAxisMs = (ms: number) => (ms === 0 ? "0 s" : fmtMs(ms));
const axis = (p: TimelinePoint, bucket: string) => {
  const at = new Date(p.t);
  return bucket === "hour"
    ? { label: at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), title: at.toLocaleString([], { dateStyle: "short", timeStyle: "short" }) }
    : { label: at.toLocaleDateString([], { month: "short", day: "numeric" }), title: at.toLocaleDateString([], { dateStyle: "medium" }) };
};
const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);

/** Activity dashboard: runs, latency, tool reliability, approvals and recent failures. */
export function ActivityView({ isAdmin, onOpenThread }: { isAdmin: boolean; onOpenThread: (id: string) => void }) {
  const [days, setDays] = useState(7);
  const [mine, setMine] = useState(false);
  const [data, setData] = useState<MetricsOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState<"overview" | "conversations" | "evals">("overview");
  const [refreshKey, setRefreshKey] = useState(0);

  const load = useCallback(() => {
    setLoading(true);
    api
      .metrics(days, mine)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [days, mine]);
  useEffect(load, [load]);

  const t = data?.totals;
  const approvals = Object.entries(data?.approvals ?? {}).sort((a, b) => b[1] - a[1]);
  const approvalMax = Math.max(1, ...approvals.map(([, n]) => n));
  // Tool totals come from the audit log (same source as the per-server table).
  const toolCalls = data?.servers.reduce((a, s) => a + s.calls, 0) ?? 0;
  const toolErrors = data?.servers.reduce((a, s) => a + s.errors, 0) ?? 0;

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" data-testid="activity-panel">
      <header className="shrink-0 border-b border-border px-4 pt-4 sm:px-8 sm:pt-7">
        <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
          <div className="min-w-[min(100%,20rem)] flex-1">
            <div className="flex items-center gap-2">
              <MobileMenuButton />
              <h1 className="display-type text-[22px] leading-tight text-fg">Activity</h1>
            </div>
            <p className="mt-0.5 text-[13px] text-fg-muted">
              {tab === "evals" ? "How well the agent does on test tasks" : `${data?.scope === "all" ? "All users" : "Your runs"} · tool calls, model time, approvals and failures`}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="flex rounded-lg border border-border bg-surface-1 p-0.5" role="group" aria-label="Time range">
              {RANGES.map((r) => (
                <button
                  key={r.days}
                  type="button"
                  onClick={() => setDays(r.days)}
                  aria-pressed={days === r.days}
                  className={`h-7 rounded-md px-3 text-[12.5px] font-medium transition-colors ${days === r.days ? "bg-surface-3 text-fg shadow-sm" : "text-fg-muted hover:text-fg"}`}
                >
                  {r.label}
                </button>
              ))}
            </div>
            {isAdmin && tab !== "evals" && (
              <label className="flex h-7 cursor-pointer items-center gap-2 rounded-lg border border-border bg-surface-1 px-2.5 text-[12.5px] text-fg-muted select-none">
                <input type="checkbox" className="accent-[var(--c-accent)]" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only mine
              </label>
            )}
            <IconButton
              label="Refresh"
              variant="secondary"
              onClick={() => {
                load();
                setRefreshKey((k) => k + 1);
              }}
              disabled={loading}
            >
              {loading ? <Spinner /> : <RefreshCw size={13} />}
            </IconButton>
          </div>
        </div>
        <div className="mt-3 flex gap-1" role="tablist">
          {(["overview", "conversations", ...(isAdmin ? (["evals"] as const) : [])] as const).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={tab === k}
              onClick={() => setTab(k)}
              className={`-mb-px border-b-2 px-3 py-2.5 text-[13px] capitalize transition-colors ${tab === k ? "border-accent font-medium text-fg" : "border-transparent text-fg-subtle hover:text-fg"}`}
            >
              {k}
            </button>
          ))}
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-5xl space-y-8 px-4 py-6 sm:px-6">
          {tab === "conversations" && (
            <ConversationsView days={days} mine={mine} refreshKey={refreshKey} onOpenThread={onOpenThread} />
          )}
          {tab === "evals" && isAdmin && <EvalsView refreshKey={refreshKey} days={days} />}
          {tab === "overview" && error && <p className="rounded-lg bg-danger-soft p-2.5 text-[12.5px] text-danger">{error}</p>}
          {tab === "overview" && !data && !error && <OverviewSkeleton />}
          {tab === "overview" && data && t && (
            <>
              {isAdmin && !mine && <EvalGlance onOpen={() => setTab("evals")} />}

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Stat label="Runs" value={fmtNum(t.runs)} sub={`${pct(t.success_rate)} completed · ${fmtNum(t.errors)} failed`} />
                <Stat label="Response time" value={fmtMs(t.p50_ms)} sub={`median · p95 ${fmtMs(t.p95_ms)}`} />
                <Stat label="Tool calls" value={fmtNum(toolCalls)} sub={`${fmtNum(toolErrors)} errors · ${fmtMs(t.tool_ms)} total`} />
                <Stat
                  label="Model"
                  value={`${fmtNum(t.llm_calls)} calls`}
                  sub={`${fmtMs(t.llm_ms)} · ${fmtNum(t.input_tokens + t.output_tokens)} tokens`}
                />
                <Stat label="Failed runs" value={pct(t.success_rate == null ? null : 1 - t.success_rate)} sub={`${fmtNum(t.errors)} failed · ${fmtNum(t.cancelled)} stopped`} />
                <Stat label="Failed tool calls" value={pct(toolCalls ? toolErrors / toolCalls : null)} sub={`${fmtNum(toolErrors)} of ${fmtNum(toolCalls)}`} />
                <Stat label="Tokens per run" value={fmtNum(t.runs ? Math.round((t.input_tokens + t.output_tokens) / t.runs) : null)} sub={`${fmtNum(t.input_tokens)} read · ${fmtNum(t.output_tokens)} written`} />
                <Stat label="Work per run" value={t.runs ? `${(t.llm_calls / t.runs).toFixed(1)} model calls` : "–"} sub={t.runs ? `${(toolCalls / t.runs).toFixed(1)} tool calls` : "no runs"} />
              </div>

              <Section
                title="Where the time goes"
                hint={`${data.time_breakdown.runs} run${data.time_breakdown.runs === 1 ? "" : "s"} with timing details in this period (local Ollama models report them). Hover a segment for its total.`}
              >
                <TimeBreakdown
                  load={data.time_breakdown.load_ms}
                  prompt={data.time_breakdown.prompt_ms}
                  gen={data.time_breakdown.gen_ms}
                  tools={data.time_breakdown.tool_ms}
                  llm={data.time_breakdown.llm_ms}
                  inputTokens={data.time_breakdown.input_tokens}
                  llmCalls={data.time_breakdown.llm_calls}
                />
              </Section>

              <Section title={`Runs per ${data.range.bucket}`} hint="Hover a bar for details. Failed runs are the red part of each bar.">
                <Timeline points={data.timeline} bucket={data.range.bucket} />
              </Section>

              <div className="grid gap-x-10 gap-y-8 lg:grid-cols-2">
                <Section title="Response time" hint="Completed answers. p95: 19 of 20 are faster.">
                  <LineChart
                    label={`Median and p95 response time per ${data.range.bucket}`}
                    names={["Median", "p95"]}
                    format={fmtAxisMs}
                    points={data.timeline.map((p) => ({ ...axis(p, data.range.bucket), values: [p.p50_ms, p.p95_ms] }))}
                  />
                </Section>
                <Section title="Tokens" hint="Read: prompts with tools and history. Written: answers and tool calls.">
                  <LineChart
                    label={`Tokens per ${data.range.bucket}`}
                    names={["Read", "Written"]}
                    format={fmtCompact}
                    points={data.timeline.map((p) => ({ ...axis(p, data.range.bucket), values: [p.input_tokens, p.output_tokens] }))}
                  />
                </Section>
              </div>

              <Section title="Models" hint="Writing speed is reported by local Ollama models only.">
                {data.models.length === 0 ? (
                  <Empty>No model calls in this period.</Empty>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[600px] text-[13px] tabular-nums">
                      <thead>
                        <tr className="text-[12.5px] text-fg-subtle [&>th]:py-1 [&>th]:text-right [&>th]:font-medium">
                          <th className="!text-left">Model</th>
                          <th>Runs</th>
                          <th>Failed</th>
                          <th>Median</th>
                          <th>p95</th>
                          <th>Calls</th>
                          <th>Tokens read</th>
                          <th>Written</th>
                          <th>Speed</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.models.map((m) => (
                          <tr key={m.model} className="border-t border-border [&>td]:py-2 [&>td]:text-right">
                            <td className="!text-left font-mono text-[12.5px] text-fg">{m.model}</td>
                            <td>{fmtNum(m.runs)}</td>
                            <td className={m.errors ? "text-danger" : ""}>{fmtNum(m.errors)}</td>
                            <td>{fmtMs(m.p50_ms)}</td>
                            <td>{fmtMs(m.p95_ms)}</td>
                            <td>{fmtNum(m.llm_calls)}</td>
                            <td>{fmtCompact(m.input_tokens)}</td>
                            <td>{fmtCompact(m.output_tokens)}</td>
                            <td>{m.tokens_per_s ? `${m.tokens_per_s} tok/s` : "–"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Section>

              <div className="grid gap-6 lg:grid-cols-2">
                <Section title="Tool reliability by server">
                  {data.servers.length === 0 ? (
                    <Empty>No tool calls in this period.</Empty>
                  ) : (
                    <table className="w-full text-[13px]">
                      <thead>
                        <tr className="text-left text-[12.5px] text-fg-subtle">
                          <th className="py-1 font-medium">Server</th>
                          <th className="py-1 text-right font-medium">Calls</th>
                          <th className="py-1 text-right font-medium">Errors</th>
                          <th className="py-1 text-right font-medium">Median</th>
                          <th className="py-1 text-right font-medium">p95</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.servers.map((s) => (
                          <tr key={s.server} className="border-t border-border">
                            <td className="py-2">
                              <span className="inline-flex items-center gap-2">
                                <ServerTile name={s.server} size="xs" />
                                <span title={serverName(s.server)}>{s.server}</span>
                              </span>
                              {s.state && s.state !== "connected" && (
                                <span className="ml-1.5 text-[12.5px] text-warn">({s.state.replace("_", " ")})</span>
                              )}
                            </td>
                            <td className="py-1.5 text-right tabular-nums">{fmtNum(s.calls)}</td>
                            <td className="py-1.5 text-right tabular-nums">
                              {s.errors > 0 ? (
                                <span className="inline-flex items-center gap-1 text-danger">
                                  <AlertTriangle size={12} aria-hidden />
                                  {s.errors} ({pct(s.calls ? s.errors / s.calls : 0)})
                                </span>
                              ) : (
                                0
                              )}
                            </td>
                            <td className="py-1.5 text-right tabular-nums">{fmtMs(s.p50_ms)}</td>
                            <td className="py-1.5 text-right tabular-nums">{fmtMs(s.p95_ms)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </Section>

                <Section title="Approval decisions" hint="How each tool call was allowed or stopped.">
                  {approvals.length === 0 ? (
                    <Empty>No tool calls in this period.</Empty>
                  ) : (
                    <ul className="space-y-2">
                      {approvals.map(([decision, n]) => (
                        <li key={decision} className="grid grid-cols-[8rem_1fr_3rem] items-center gap-2 text-[13.5px]" title={`${decision}: ${n}`}>
                          <span className="text-fg-muted">{DECISION_LABEL[decision] ?? decision}</span>
                          <span className="h-2.5 rounded-r bg-surface-3">
                            <span className="block h-full rounded-r bg-accent" style={{ width: `${(n / approvalMax) * 100}%` }} />
                          </span>
                          <span className="text-right tabular-nums">{n}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </Section>
              </div>

              <Section title="Most used tools">
                {data.tools.length === 0 ? (
                  <Empty>No tool calls in this period.</Empty>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {data.tools.map((x) => (
                      <span key={x.tool} className="rounded-lg border border-border bg-surface-1 px-2 py-1 text-[12.5px]" title={`median ${fmtMs(x.p50_ms)}`}>
                        <span className="font-mono">{x.tool}</span> <span className="tabular-nums text-fg-subtle">×{x.calls}</span>
                        {x.errors > 0 && <span className="ml-1 text-danger">{x.errors} failed</span>}
                      </span>
                    ))}
                  </div>
                )}
              </Section>

              <Section title="Recent failures">
                {data.failures.length === 0 ? (
                  <p className="flex items-center gap-1.5 text-[13.5px] text-fg-subtle">
                    <CheckCircle2 size={13} className="text-ok" aria-hidden /> No failures in this period.
                  </p>
                ) : (
                  <ul className="divide-y divide-border text-[13.5px]">
                    {data.failures.map((f, i) => (
                      <li key={i} className="flex items-start gap-3 py-2">
                        <span className="w-28 shrink-0 text-[12.5px] text-fg-subtle">{new Date(f.at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <Badge tone="danger">{f.kind === "run" ? "run failed" : "tool error"}</Badge>
                            {f.tool && <span className="font-mono text-[12.5px]">{f.tool}</span>}
                          </div>
                          <p className="mt-0.5 line-clamp-2 text-[12.5px] text-fg-muted">{f.error || "(no message)"}</p>
                        </div>
                        {f.thread_id && (
                          <button type="button" className="shrink-0 text-[12.5px] text-accent-fg hover:underline" onClick={() => onOpenThread(f.thread_id!)}>
                            Open chat
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </Section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const DECISION_LABEL: Record<string, string> = {
  auto: "Automatic",
  approved: "Approved",
  approved_session: "Approved (session)",
  edited: "Edited & approved",
  rejected: "Rejected",
  blocked: "Blocked by policy",
};

function Stat({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="rounded-2xl bg-surface-1 p-4">
      <div className="text-[12.5px] text-fg-subtle">{label}</div>
      <div className="mt-1.5 text-[17px] font-semibold tracking-[-0.02em] text-fg tabular-nums">{value}</div>
      <div className="mt-0.5 text-[12px] text-fg-subtle">{sub}</div>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="text-[13.5px] font-semibold text-fg">{title}</h3>
      {hint && <p className="mb-2 text-[12.5px] text-fg-subtle">{hint}</p>}
      <div className={hint ? "" : "mt-2"}>{children}</div>
    </section>
  );
}

function OverviewSkeleton() {
  return (
    <div className="space-y-8">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-[104px] !rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-24 w-full !rounded-xl" />
      <Skeleton className="h-44 w-full !rounded-xl" />
    </div>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-[13.5px] text-fg-subtle">{children}</p>;
}

function Timeline({ points, bucket }: { points: TimelinePoint[]; bucket: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...points.map((p) => p.runs));
  // Drawn at its real width, so the labels keep their size on any screen.
  const box = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(720);
  useEffect(() => {
    const watch = new ResizeObserver(([e]) => e && setW(Math.max(200, Math.round(e.contentRect.width))));
    if (box.current) watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  const H = 150;
  const slot = W / Math.max(points.length, 1);
  const bar = Math.max(2, Math.min(22, slot - 2));
  const label = (iso: string) =>
    new Date(iso).toLocaleString([], bucket === "hour" ? { hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" });
  const tickEvery = Math.max(1, Math.ceil(points.length / Math.min(8, Math.floor(W / 56))));
  const h = hover != null ? points[hover] : null;

  return (
    <div ref={box} className="relative">
      <svg viewBox={`0 0 ${W} ${H + 20}`} className="w-full" role="img" aria-label={`Runs per ${bucket}`} onMouseLeave={() => setHover(null)}>
        {[0.5, 1].map((f) => (
          <g key={f}>
            <line x1={0} x2={W} y1={H - H * f} y2={H - H * f} className="stroke-[var(--c-border)]" strokeWidth={1} />
            <text x={0} y={H - H * f + 11} className="fill-[var(--c-fg-subtle)] text-[11px]">
              {Math.round(max * f)}
            </text>
          </g>
        ))}
        <line x1={0} x2={W} y1={H} y2={H} className="stroke-[var(--c-border-strong)]" strokeWidth={1} />
        {points.map((p, i) => {
          const x = i * slot + (slot - bar) / 2;
          const okH = ((p.runs - p.errors) / max) * H;
          const errH = (p.errors / max) * H;
          return (
            <g key={p.t} onMouseEnter={() => setHover(i)}>
              <rect x={i * slot} y={0} width={slot} height={H} fill="transparent" />
              {p.runs > 0 && (
                <>
                  <rect x={x} y={H - okH} width={bar} height={Math.max(okH, 0)} rx={Math.min(3, bar / 3)} className={hover === i ? "fill-[var(--c-fg-muted)]" : "fill-[var(--c-fg)]"} />
                  {p.errors > 0 && <rect x={x} y={H - okH - errH - (okH > 0 ? 2 : 0)} width={bar} height={errH} rx={Math.min(3, bar / 3)} className="fill-[var(--c-danger)]" />}
                </>
              )}
              {i % tickEvery === 0 && (
                <text x={i * slot + slot / 2} y={H + 14} textAnchor="middle" className="fill-[var(--c-fg-subtle)] text-[11px]">
                  {label(p.t)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {h && hover != null && (
        <div
          className="pointer-events-none absolute top-0 z-10 rounded-lg border border-border-strong bg-surface-1 px-2.5 py-1.5 text-[12.5px] shadow-[var(--shadow-pop)]"
          style={{ left: `${Math.min(((hover + 0.5) / points.length) * 100, 80)}%` }}
        >
          <div className="font-medium">{new Date(h.t).toLocaleString([], bucket === "hour" ? { dateStyle: "short", timeStyle: "short" } : { dateStyle: "medium" })}</div>
          <div>
            {h.runs} runs{h.errors > 0 && <span className="text-danger"> · {h.errors} failed</span>}
          </div>
          <div className="text-fg-subtle">
            {h.tool_calls} tool calls ({h.tool_errors} errors) · model {fmtMs(h.llm_ms)}
          </div>
        </div>
      )}
    </div>
  );
}
