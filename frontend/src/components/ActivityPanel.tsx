import { AlertTriangle, CheckCircle2, RefreshCw, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { MetricsOverview, TimelinePoint } from "../api/types";
import { ConversationsView } from "./ConversationsView";
import { TimeBreakdown } from "./TimeBreakdown";
import { Badge, Button, Spinner } from "./ui";

const RANGES = [
  { days: 1, label: "24h" },
  { days: 7, label: "7d" },
  { days: 30, label: "30d" },
];

const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60_000).toFixed(1)} min`;
const fmtNum = (n: number | null | undefined) => (n == null ? "–" : n.toLocaleString());
const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);

/** Activity dashboard: runs, latency, tool reliability, approvals and recent failures. */
export function ActivityPanel({ isAdmin, onClose, onOpenThread }: { isAdmin: boolean; onClose: () => void; onOpenThread: (id: string) => void }) {
  const [days, setDays] = useState(7);
  const [mine, setMine] = useState(false);
  const [data, setData] = useState<MetricsOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState<"overview" | "conversations">("overview");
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
    <div className="fixed inset-0 z-20 flex justify-end bg-black/20" onClick={onClose}>
      <div
        className="flex h-full w-full max-w-4xl flex-col border-l border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Activity"
        data-testid="activity-panel"
      >
        <div className="flex items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
          <div>
            <h2 className="font-semibold">Activity</h2>
            <p className="text-xs text-zinc-500">
              {data?.scope === "all" ? "All users" : "Your runs"} · tool calls, model time, approvals and failures
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="flex rounded-lg border border-zinc-200 p-0.5 dark:border-zinc-700" role="group" aria-label="Time range">
              {RANGES.map((r) => (
                <button
                  key={r.days}
                  type="button"
                  onClick={() => setDays(r.days)}
                  aria-pressed={days === r.days}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium ${days === r.days ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800"}`}
                >
                  {r.label}
                </button>
              ))}
            </div>
            {isAdmin && (
              <label className="flex items-center gap-1.5 text-xs text-zinc-600 dark:text-zinc-400">
                <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only mine
              </label>
            )}
            <Button
              variant="ghost"
              onClick={() => {
                load();
                setRefreshKey((k) => k + 1);
              }}
              aria-label="Refresh"
              disabled={loading}
            >
              {loading ? <Spinner /> : <RefreshCw size={14} />}
            </Button>
            <Button variant="ghost" onClick={onClose} aria-label="Close">
              <X size={16} />
            </Button>
          </div>
        </div>

        <div className="flex gap-1 border-b border-zinc-200 px-4 dark:border-zinc-800" role="tablist">
          {(["overview", "conversations"] as const).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={tab === k}
              onClick={() => setTab(k)}
              className={`-mb-px border-b-2 px-3 py-2 text-sm capitalize ${tab === k ? "border-indigo-600 font-medium text-zinc-900 dark:text-zinc-100" : "border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200"}`}
            >
              {k}
            </button>
          ))}
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto p-4">
          {tab === "conversations" && (
            <ConversationsView days={days} mine={mine} refreshKey={refreshKey} onOpenThread={onOpenThread} />
          )}
          {tab === "overview" && error && <p className="rounded-md bg-red-50 p-2 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">{error}</p>}
          {tab === "overview" && !data && !error && <Spinner />}
          {tab === "overview" && data && t && (
            <>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Stat label="Runs" value={fmtNum(t.runs)} sub={`${pct(t.success_rate)} completed · ${fmtNum(t.errors)} failed`} />
                <Stat label="Response time" value={fmtMs(t.p50_ms)} sub={`median · p95 ${fmtMs(t.p95_ms)}`} />
                <Stat label="Tool calls" value={fmtNum(toolCalls)} sub={`${fmtNum(toolErrors)} errors · ${fmtMs(t.tool_ms)} total`} />
                <Stat
                  label="Model"
                  value={`${fmtNum(t.llm_calls)} calls`}
                  sub={`${fmtMs(t.llm_ms)} · ${fmtNum(t.input_tokens + t.output_tokens)} tokens`}
                />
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

              <div className="grid gap-6 lg:grid-cols-2">
                <Section title="Tool reliability by server">
                  {data.servers.length === 0 ? (
                    <Empty>No tool calls in this period.</Empty>
                  ) : (
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="text-left text-xs text-zinc-500">
                          <th className="py-1 font-medium">Server</th>
                          <th className="py-1 text-right font-medium">Calls</th>
                          <th className="py-1 text-right font-medium">Errors</th>
                          <th className="py-1 text-right font-medium">Median</th>
                          <th className="py-1 text-right font-medium">p95</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.servers.map((s) => (
                          <tr key={s.server} className="border-t border-zinc-100 dark:border-zinc-800">
                            <td className="py-1.5">
                              {s.server}
                              {s.state && s.state !== "connected" && (
                                <span className="ml-1.5 text-xs text-amber-700 dark:text-amber-400">({s.state.replace("_", " ")})</span>
                              )}
                            </td>
                            <td className="py-1.5 text-right tabular-nums">{fmtNum(s.calls)}</td>
                            <td className="py-1.5 text-right tabular-nums">
                              {s.errors > 0 ? (
                                <span className="inline-flex items-center gap-1 text-red-700 dark:text-red-400">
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
                        <li key={decision} className="grid grid-cols-[8rem_1fr_3rem] items-center gap-2 text-sm" title={`${decision}: ${n}`}>
                          <span className="text-zinc-600 dark:text-zinc-400">{DECISION_LABEL[decision] ?? decision}</span>
                          <span className="h-2.5 rounded-r bg-zinc-100 dark:bg-zinc-800">
                            <span className="block h-full rounded-r bg-indigo-500" style={{ width: `${(n / approvalMax) * 100}%` }} />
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
                      <span key={x.tool} className="rounded-lg border border-zinc-200 px-2 py-1 text-xs dark:border-zinc-700" title={`median ${fmtMs(x.p50_ms)}`}>
                        <span className="font-mono">{x.tool}</span> <span className="tabular-nums text-zinc-500">×{x.calls}</span>
                        {x.errors > 0 && <span className="ml-1 text-red-700 dark:text-red-400">{x.errors} failed</span>}
                      </span>
                    ))}
                  </div>
                )}
              </Section>

              <Section title="Recent failures">
                {data.failures.length === 0 ? (
                  <p className="flex items-center gap-1.5 text-sm text-zinc-500">
                    <CheckCircle2 size={14} className="text-emerald-600" aria-hidden /> No failures in this period.
                  </p>
                ) : (
                  <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
                    {data.failures.map((f, i) => (
                      <li key={i} className="flex items-start gap-3 py-2">
                        <span className="w-28 shrink-0 text-xs text-zinc-500">{new Date(f.at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <Badge className="bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-950 dark:text-red-300">{f.kind === "run" ? "run failed" : "tool error"}</Badge>
                            {f.tool && <span className="font-mono text-xs">{f.tool}</span>}
                          </div>
                          <p className="mt-0.5 line-clamp-2 text-xs text-zinc-600 dark:text-zinc-400">{f.error || "(no message)"}</p>
                        </div>
                        {f.thread_id && (
                          <button type="button" className="shrink-0 text-xs text-indigo-600 hover:underline" onClick={() => onOpenThread(f.thread_id!)}>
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
    <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
      <div className="text-xs text-zinc-500">{label}</div>
      <div className="mt-1 text-xl font-semibold tabular-nums">{value}</div>
      <div className="mt-0.5 text-[11px] text-zinc-500">{sub}</div>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="text-sm font-medium">{title}</h3>
      {hint && <p className="mb-2 text-xs text-zinc-500">{hint}</p>}
      <div className={hint ? "" : "mt-2"}>{children}</div>
    </section>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-zinc-500">{children}</p>;
}

function Timeline({ points, bucket }: { points: TimelinePoint[]; bucket: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...points.map((p) => p.runs));
  const W = 720;
  const H = 140;
  const slot = W / Math.max(points.length, 1);
  const bar = Math.max(2, Math.min(28, slot - 2));
  const label = (iso: string) =>
    new Date(iso).toLocaleString([], bucket === "hour" ? { hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" });
  const tickEvery = Math.ceil(points.length / 8);
  const h = hover != null ? points[hover] : null;

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H + 20}`} className="w-full" role="img" aria-label={`Runs per ${bucket}`} onMouseLeave={() => setHover(null)}>
        {[0.5, 1].map((f) => (
          <g key={f}>
            <line x1={0} x2={W} y1={H - H * f} y2={H - H * f} className="stroke-zinc-100 dark:stroke-zinc-800" strokeWidth={1} />
            <text x={0} y={H - H * f + 11} className="fill-zinc-400 text-[10px]">
              {Math.round(max * f)}
            </text>
          </g>
        ))}
        <line x1={0} x2={W} y1={H} y2={H} className="stroke-zinc-300 dark:stroke-zinc-700" strokeWidth={1} />
        {points.map((p, i) => {
          const x = i * slot + (slot - bar) / 2;
          const okH = ((p.runs - p.errors) / max) * H;
          const errH = (p.errors / max) * H;
          return (
            <g key={p.t} onMouseEnter={() => setHover(i)}>
              <rect x={i * slot} y={0} width={slot} height={H} fill="transparent" />
              {p.runs > 0 && (
                <>
                  <rect x={x} y={H - okH} width={bar} height={Math.max(okH, 0)} rx={Math.min(3, bar / 3)} className={hover === i ? "fill-indigo-600" : "fill-indigo-500"} />
                  {p.errors > 0 && <rect x={x} y={H - okH - errH - (okH > 0 ? 2 : 0)} width={bar} height={errH} rx={Math.min(3, bar / 3)} className="fill-red-500" />}
                </>
              )}
              {i % tickEvery === 0 && (
                <text x={i * slot + slot / 2} y={H + 14} textAnchor="middle" className="fill-zinc-400 text-[10px]">
                  {label(p.t)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {h && hover != null && (
        <div
          className="pointer-events-none absolute top-0 z-10 rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-xs shadow-md dark:border-zinc-700 dark:bg-zinc-800"
          style={{ left: `${Math.min(((hover + 0.5) / points.length) * 100, 80)}%` }}
        >
          <div className="font-medium">{new Date(h.t).toLocaleString([], bucket === "hour" ? { dateStyle: "short", timeStyle: "short" } : { dateStyle: "medium" })}</div>
          <div>
            {h.runs} runs{h.errors > 0 && <span className="text-red-700 dark:text-red-400"> · {h.errors} failed</span>}
          </div>
          <div className="text-zinc-500">
            {h.tool_calls} tool calls ({h.tool_errors} errors) · model {fmtMs(h.llm_ms)}
          </div>
        </div>
      )}
    </div>
  );
}
