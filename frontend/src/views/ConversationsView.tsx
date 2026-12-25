import { AlertTriangle, Ban, Check, ChevronDown, ChevronRight, Clock, Lock, MessageSquare, Search, User, Wrench } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ConversationActivity, ToolCallActivity, TurnActivity } from "../api/types";
import { Badge, Skeleton, splitToolName } from "../components/ui";
import { fmtDateTime as fmtTime, fmtMs } from "../lib/format";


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
        className="flex h-8 items-center gap-2 rounded-lg border border-border-strong bg-surface-1 px-3 focus-within:border-accent"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(query.trim());
        }}
      >
        <Search size={13} className="text-fg-subtle" aria-hidden />
        <input
          className="min-w-0 flex-1 bg-transparent py-1.5 text-[13.5px] outline-none"
          placeholder="Search titles, questions and answers… (Enter)"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search conversations"
        />
      </form>
      {error && <p className="rounded-lg bg-danger-soft p-2.5 text-[12.5px] text-danger">{error}</p>}
      {data === null && !error && <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-9 w-full !rounded-xl" />)}</div>}
      {data?.length === 0 && <p className="text-[13.5px] text-fg-subtle">No conversations in this period{applied ? " match the search" : ""}.</p>}
      <ul className="space-y-2">
        {data?.map((c) => (
          <li key={c.thread_id} className="rounded-xl border border-border bg-surface-1" data-testid="conversation">
            <button type="button" onClick={() => toggle(c.thread_id)} className="flex w-full items-center gap-2 px-3 py-2 text-left" aria-expanded={open.has(c.thread_id)}>
              {open.has(c.thread_id) ? <ChevronDown size={13} aria-hidden /> : <ChevronRight size={13} aria-hidden />}
              <MessageSquare size={13} className="shrink-0 text-fg-subtle" aria-hidden />
              <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium">{c.title}</span>
              {scope === "all" && (
                <span className="hidden items-center gap-1 text-[12.5px] text-fg-subtle sm:flex">
                  <User size={11} aria-hidden />
                  {c.user_email}
                </span>
              )}
              <span className="text-[12.5px] tabular-nums text-fg-subtle">
                {c.runs} turn{c.runs === 1 ? "" : "s"} · {c.tool_calls} tool{c.tool_calls === 1 ? "" : "s"}
              </span>
              {c.errors > 0 && (
                <span className="flex items-center gap-1 text-[12.5px] text-danger">
                  <AlertTriangle size={12} aria-hidden />
                  {c.errors}
                </span>
              )}
              <span className="whitespace-nowrap text-right text-[12.5px] text-fg-subtle">{fmtTime(c.last_at)}</span>
            </button>
            {open.has(c.thread_id) && (
              <div className="space-y-3 border-t border-border px-3 py-3">
                {c.turns.map((t, i) => (
                  <Turn key={t.run_id} turn={t} last={i === c.turns.length - 1} />
                ))}
                {c.own && (
                  <button type="button" className="text-[12.5px] text-accent-fg hover:underline" onClick={() => onOpenThread(c.thread_id)}>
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
  const [full, setFull] = useState(false);
  return (
    <div className="space-y-1.5" data-testid="turn">
      <div className="flex items-start gap-2">
        <span className={`mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium ${approval ? "bg-warn-soft text-warn" : "bg-accent-soft text-accent-fg"}`}>
          {approval ? "APPROVAL" : "USER"}
        </span>
        <p className="min-w-0 flex-1 whitespace-pre-wrap text-[13.5px]">{turn.input ?? <span className="text-fg-subtle">(not recorded)</span>}</p>
        <span className="flex shrink-0 items-center gap-1 text-[12px] text-fg-subtle">
          <Clock size={11} aria-hidden />
          {turn.model && <span className="rounded bg-surface-3 px-1 font-mono">{turn.model}</span>}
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
        <ol className="ml-12 space-y-1 border-l-2 border-border pl-3">
          {turn.tools.map((x, i) => (
            <ToolRow key={i} call={x} />
          ))}
        </ol>
      )}
      {turn.hidden && (
        <p className="ml-12 flex items-center gap-1.5 text-[12.5px] text-fg-subtle">
          <Lock size={11} aria-hidden /> Answer hidden: it may contain this person's own data
        </p>
      )}
      {turn.output && (
        <div className="ml-12 rounded-lg bg-surface-2 px-3 py-2 text-[13.5px] text-fg-muted">
          <span className={`whitespace-pre-wrap ${full ? "" : "line-clamp-4"}`}>{turn.output}</span>
          {(turn.output.length > 300 || turn.output.split("\n").length > 4) && (
            <button type="button" onClick={() => setFull(!full)} className="mt-1 text-[12px] text-fg-subtle underline underline-offset-2 hover:text-fg">
              {full ? "Show less" : "Show the whole answer"}
            </button>
          )}
        </div>
      )}
      {turn.status === "awaiting_approval" && (
        <p className="ml-12 text-[12.5px] text-warn">
          {last ? "Waiting for approval…" : "Paused for approval (continued below)"}
        </p>
      )}
      {turn.status === "error" && <p className="ml-12 text-[12.5px] text-danger">Run failed: {turn.error}</p>}
    </div>
  );
}

function ToolRow({ call }: { call: ToolCallActivity }) {
  const auto = call.tool === "documents__search_auto";
  const { server, tool } = auto ? { server: "documents", tool: "search (automatic)" } : splitToolName(call.tool);
  const icon =
    call.status === "success" ? (
      <Check size={12} className="text-ok" aria-label="success" />
    ) : call.status === "error" ? (
      <AlertTriangle size={12} className="text-danger" aria-label="error" />
    ) : (
      <Ban size={12} className="text-fg-subtle" aria-label="not run" />
    );
  return (
    <li className="text-[12.5px]" data-testid="tool-call-row">
      <div className="flex items-center gap-1.5">
        {icon}
        <Wrench size={11} className="text-fg-subtle" aria-hidden />
        <span className="font-medium">{tool}</span>
        <span className="text-fg-subtle">{server}</span>
        <Badge>{DECISION[call.decision] ?? call.decision}</Badge>
        <span className="tabular-nums text-fg-subtle">{fmtMs(call.duration_ms)}</span>
        {call.private && (
          <span className="flex items-center gap-1 text-fg-subtle" title="This call used the person's own data (a linked account or an uploaded file).">
            <Lock size={10} aria-hidden /> private
          </span>
        )}
      </div>
      {call.args && <div className="ml-6 truncate font-mono text-[12px] text-fg-subtle" title={call.args}>{call.args}</div>}
      {call.result && (
        <details className="ml-6 text-[12px] text-fg-muted">
          <summary className="cursor-pointer text-fg-subtle select-none hover:text-fg">What it returned</summary>
          <pre className="mt-1 max-h-60 overflow-auto rounded-lg bg-surface-2 p-2 font-mono text-[11.5px] break-words whitespace-pre-wrap">{call.result}</pre>
        </details>
      )}
      {call.error && <div className="ml-6 text-[12px] text-danger">{call.error}</div>}
    </li>
  );
}
