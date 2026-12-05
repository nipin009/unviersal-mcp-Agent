import { AlertTriangle, Ban, Check, ChevronDown, ChevronRight, Clock, MessageSquare, Search, User, Wrench } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ConversationActivity, ToolCallActivity, TurnActivity } from "../api/types";
import { Badge, Spinner, splitToolName } from "./ui";

const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60_000).toFixed(1)} min`;
const fmtTime = (iso: string) => new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" });

const DECISION: Record<string, string> = {
  auto: "auto",
  approved: "approved",
  approved_session: "approved (session)",
  edited: "edited",
  rejected: "rejected",
  blocked: "blocked",
};

/** Recent conversations: each turn's request, the tools called to answer it, and the answer. */
export function ConversationsView({
  days,
  mine,
  refreshKey,
  onOpenThread,
}: {
  days: number;
  mine: boolean;
  refreshKey: number;
  onOpenThread: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [data, setData] = useState<ConversationActivity[] | null>(null);
  const [scope, setScope] = useState<"all" | "mine">("mine");
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());

  useEffect(() => {
    setData(null);
    api
      .conversations(days, mine, applied)
      .then((d) => {
        setData(d.conversations);
        setScope(d.scope);
        setError(null);
        const first = d.conversations[0];
        if (first) setOpen((s) => (s.size ? s : new Set([first.thread_id])));
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, [days, mine, applied, refreshKey]);

  const toggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  return (
    <div className="space-y-3" data-testid="conversations-view">
      <form
        className="flex items-center gap-2 rounded-lg border border-zinc-200 px-2 dark:border-zinc-700"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(query.trim());
        }}
      >
        <Search size={14} className="text-zinc-400" aria-hidden />
        <input
          className="min-w-0 flex-1 bg-transparent py-1.5 text-sm outline-none"
          placeholder="Search titles, questions and answers… (Enter)"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search conversations"
        />
      </form>
      {error && <p className="rounded-md bg-red-50 p-2 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">{error}</p>}
      {data === null && !error && <Spinner />}
      {data?.length === 0 && <p className="text-sm text-zinc-500">No conversations in this period{applied ? " match the search" : ""}.</p>}
      <ul className="space-y-2">
        {data?.map((c) => (
          <li key={c.thread_id} className="rounded-xl border border-zinc-200 dark:border-zinc-800" data-testid="conversation">
            <button type="button" onClick={() => toggle(c.thread_id)} className="flex w-full items-center gap-2 px-3 py-2 text-left" aria-expanded={open.has(c.thread_id)}>
              {open.has(c.thread_id) ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
              <MessageSquare size={14} className="shrink-0 text-zinc-400" aria-hidden />
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{c.title}</span>
              {scope === "all" && (
                <span className="hidden items-center gap-1 text-xs text-zinc-500 sm:flex">
                  <User size={11} aria-hidden />
                  {c.user_email}
                </span>
              )}
              <span className="text-xs tabular-nums text-zinc-500">
                {c.runs} turn{c.runs === 1 ? "" : "s"} · {c.tool_calls} tool{c.tool_calls === 1 ? "" : "s"}
              </span>
              {c.errors > 0 && (
                <span className="flex items-center gap-1 text-xs text-red-700 dark:text-red-400">
                  <AlertTriangle size={12} aria-hidden />
                  {c.errors}
                </span>
              )}
              <span className="whitespace-nowrap text-right text-xs text-zinc-500">{fmtTime(c.last_at)}</span>
            </button>
            {open.has(c.thread_id) && (
              <div className="space-y-3 border-t border-zinc-100 px-3 py-3 dark:border-zinc-800">
                {c.turns.map((t, i) => (
                  <Turn key={t.run_id} turn={t} last={i === c.turns.length - 1} />
                ))}
                {c.own && (
                  <button type="button" className="text-xs text-indigo-600 hover:underline" onClick={() => onOpenThread(c.thread_id)}>
                    Open this chat
                  </button>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Turn({ turn, last }: { turn: TurnActivity; last: boolean }) {
  const approval = turn.kind === "approval";
  return (
    <div className="space-y-1.5" data-testid="turn">
      <div className="flex items-start gap-2">
        <span className={`mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${approval ? "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300" : "bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300"}`}>
          {approval ? "APPROVAL" : "USER"}
        </span>
        <p className="min-w-0 flex-1 whitespace-pre-wrap text-sm">{turn.input ?? <span className="text-zinc-400">(not recorded)</span>}</p>
        <span className="flex shrink-0 items-center gap-1 text-[11px] text-zinc-500">
          <Clock size={11} aria-hidden />
          {turn.model && <span className="rounded bg-zinc-100 px-1 font-mono dark:bg-zinc-800">{turn.model}</span>}
          {fmtTime(turn.started_at)} ·{" "}
          <span
            title={
              turn.prompt_ms || turn.gen_ms
                ? `Model: reading the prompt ${fmtMs(turn.prompt_ms)} (${(turn.input_tokens ?? 0).toLocaleString()} tokens), writing ${fmtMs(turn.gen_ms)}${turn.load_ms > 500 ? `, loading ${fmtMs(turn.load_ms)}` : ""}`
                : undefined
            }
          >
            {fmtMs(turn.duration_ms)}
          </span>
        </span>
      </div>
      {turn.tools.length > 0 && (
        <ol className="ml-12 space-y-1 border-l-2 border-zinc-100 pl-3 dark:border-zinc-800">
          {turn.tools.map((x, i) => (
            <ToolRow key={i} call={x} />
          ))}
        </ol>
      )}
      {turn.output && (
        <div className="ml-12 rounded-lg bg-zinc-50 px-2.5 py-1.5 text-sm text-zinc-700 dark:bg-zinc-800/60 dark:text-zinc-300">
          <span className="line-clamp-4 whitespace-pre-wrap">{turn.output}</span>
        </div>
      )}
      {turn.status === "awaiting_approval" && (
        <p className="ml-12 text-xs text-amber-700 dark:text-amber-400">
          {last ? "Waiting for approval…" : "Paused for approval (continued below)"}
        </p>
      )}
      {turn.status === "error" && <p className="ml-12 text-xs text-red-700 dark:text-red-400">Run failed: {turn.error}</p>}
    </div>
  );
}

function ToolRow({ call }: { call: ToolCallActivity }) {
  const auto = call.tool === "documents__search_auto";
  const { server, tool } = auto ? { server: "documents", tool: "search (automatic)" } : splitToolName(call.tool);
  const icon =
    call.status === "success" ? (
      <Check size={12} className="text-emerald-600" aria-label="success" />
    ) : call.status === "error" ? (
      <AlertTriangle size={12} className="text-red-600" aria-label="error" />
    ) : (
      <Ban size={12} className="text-zinc-400" aria-label="not run" />
    );
  return (
    <li className="text-xs" data-testid="tool-call-row">
      <div className="flex items-center gap-1.5">
        {icon}
        <Wrench size={11} className="text-zinc-400" aria-hidden />
        <span className="font-medium">{tool}</span>
        <span className="text-zinc-500">{server}</span>
        <Badge className="bg-zinc-50 text-zinc-600 ring-zinc-500/20 dark:bg-zinc-800 dark:text-zinc-300">{DECISION[call.decision] ?? call.decision}</Badge>
        <span className="tabular-nums text-zinc-500">{fmtMs(call.duration_ms)}</span>
      </div>
      {call.args && <div className="ml-6 truncate font-mono text-[11px] text-zinc-500" title={call.args}>{call.args}</div>}
      {call.error && <div className="ml-6 text-[11px] text-red-700 dark:text-red-400">{call.error}</div>}
    </li>
  );
}
