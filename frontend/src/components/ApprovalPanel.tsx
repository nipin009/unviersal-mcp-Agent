import { Braces, Check, Pencil, ShieldAlert, X } from "lucide-react";
import { useState } from "react";
import type { ApprovalDecision, ApprovalRequest, ApprovalRequestItem, Risk } from "../api/types";
import { serverName } from "../lib/serverMeta";
import { InputRequestItem } from "./InputRequestItem";
import { Button, RiskBadge, ServerTile, splitToolName } from "./ui";

const HEADER: Record<Risk, string> = {
  read: "border-ok/25 bg-ok-soft text-ok",
  write: "border-warn/30 bg-warn-soft text-warn",
  destructive: "border-danger/30 bg-danger-soft text-danger",
  external_comm: "border-violet/30 bg-violet-soft text-violet",
};

/** Human-in-the-loop: review, edit, approve or reject each pending tool call. */
export function ApprovalPanel({
  request,
  onSubmit,
}: {
  request: ApprovalRequest;
  onSubmit: (decisions: Record<string, ApprovalDecision>) => void;
}) {
  const [decisions, setDecisions] = useState<Record<string, ApprovalDecision>>({});
  const items = request.requests;
  const allDecided = items.every((r) => decisions[r.tool_call_id]);
  const risk: Risk = items.some((r) => r.risk === "destructive") ? "destructive" : items.some((r) => r.risk === "external_comm") ? "external_comm" : "write";
  const input = items.length === 1 && items[0]?.kind === "input";

  function decide(id: string, d: ApprovalDecision) {
    const next = { ...decisions, [id]: d };
    setDecisions(next);
    if (items.length === 1) onSubmit(next); // single request: act immediately
  }

  return (
    <div className="animate-rise-in overflow-hidden rounded-2xl border border-border-strong bg-surface-1 shadow-[var(--shadow-raised)]" data-testid="approval-panel">
      <div className={`flex items-center gap-2 border-b px-4 py-2.5 text-[13px] font-medium ${HEADER[input ? "write" : risk]}`}>
        <ShieldAlert size={15} />
        <span className="flex-1">
          {items.length === 1 ? (input ? "Confirmation requested" : "Approval required") : `${items.length} actions need approval`}
        </span>
        <span className="text-[11.5px] font-normal opacity-80">Nothing runs until you decide</span>
      </div>
      <div className="divide-y divide-border">
        {items.map((r) =>
          r.kind === "input" ? (
            <div key={r.tool_call_id} className="p-4">
              <InputRequestItem item={r} decided={decisions[r.tool_call_id]} onDecide={(d) => decide(r.tool_call_id, d)} />
            </div>
          ) : (
            <ApprovalItem key={r.tool_call_id} item={r} autoFocus={r === items[0]} decided={decisions[r.tool_call_id]} onDecide={(d) => decide(r.tool_call_id, d)} />
          ),
        )}
      </div>
      {items.length > 1 && (
        <div className="flex items-center justify-end gap-2 border-t border-border bg-surface-2/40 px-4 py-2.5">
          <span className="mr-auto text-[12px] text-fg-subtle">
            {Object.keys(decisions).length} of {items.length} decided
          </span>
          <Button variant="primary" disabled={!allDecided} onClick={() => onSubmit(decisions)}>
            Submit decisions
          </Button>
        </div>
      )}
    </div>
  );
}

function ApprovalItem({
  item,
  decided,
  autoFocus,
  onDecide,
}: {
  item: ApprovalRequestItem;
  decided: ApprovalDecision | undefined;
  autoFocus: boolean;
  onDecide: (d: ApprovalDecision) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [raw, setRaw] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [text, setText] = useState(JSON.stringify(item.args, null, 2));
  const [reason, setReason] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);
  const { server, tool } = splitToolName(item.tool);
  const srv = server || item.server || "";
  const entries = Object.entries(item.args);

  function submitEdit() {
    try {
      const args = JSON.parse(text);
      if (typeof args !== "object" || args === null || Array.isArray(args)) throw new Error("must be a JSON object");
      onDecide({ decision: "edit", args });
      setEditing(false);
    } catch (e) {
      setParseError(e instanceof Error ? e.message : "invalid JSON");
    }
  }

  return (
    <div
      className="p-4"
      onKeyDown={(e) => {
        if (e.key === "Escape" && !decided && !editing && !rejecting) {
          e.preventDefault();
          setRejecting(true);
        }
      }}
    >
      <div className="flex flex-wrap items-center gap-2">
        <ServerTile name={srv} size="md" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[14px] font-semibold text-fg">{item.title ?? tool}</span>
            <RiskBadge risk={item.risk} />
          </div>
          <div className="text-[12px] text-fg-subtle">
            {serverName(srv)} · {item.reason}
          </div>
        </div>
        {!editing && (
          <button
            type="button"
            onClick={() => setRaw((r) => !r)}
            className={`flex h-7 items-center gap-1 rounded-md px-2 text-[11.5px] transition-colors ${raw ? "bg-surface-3 text-fg" : "text-fg-subtle hover:bg-surface-2 hover:text-fg"}`}
            aria-pressed={raw}
          >
            <Braces size={12} /> JSON
          </button>
        )}
      </div>

      {editing ? (
        <div className="mt-3 space-y-2">
          <textarea
            className="h-48 w-full rounded-lg border border-border-strong bg-surface-2 p-2.5 font-mono text-[12px] text-fg focus:border-accent"
            value={text}
            autoFocus
            onChange={(e) => {
              setText(e.target.value);
              setParseError(null);
            }}
            aria-label="Edit arguments"
          />
          {parseError && <p className="text-[12px] text-danger">{parseError}</p>}
        </div>
      ) : raw || entries.length === 0 ? (
        <pre className="mt-3 max-h-56 overflow-auto rounded-lg border border-border bg-surface-2 p-2.5 font-mono text-[12px] break-words whitespace-pre-wrap text-fg-muted">
          {JSON.stringify(item.args, null, 2)}
        </pre>
      ) : (
        <dl className="mt-3 grid grid-cols-[minmax(80px,max-content)_1fr] gap-x-4 gap-y-1.5 rounded-lg border border-border bg-surface-2/60 px-3 py-2.5 text-[13px]">
          {entries.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="font-mono text-[11.5px] leading-5 text-fg-subtle">{k}</dt>
              <dd className="max-h-40 min-w-0 overflow-auto break-words whitespace-pre-wrap text-fg">{typeof v === "string" ? v : JSON.stringify(v, null, 2)}</dd>
            </div>
          ))}
        </dl>
      )}

      {rejecting && (
        <input
          className="mt-3 h-9 w-full rounded-lg border border-border-strong bg-surface-1 px-3 text-[13px] text-fg focus:border-accent"
          placeholder="Tell the agent why (optional), then press Enter"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") onDecide({ decision: "reject", message: reason || undefined });
            if (e.key === "Escape") {
              e.stopPropagation();
              setRejecting(false);
            }
          }}
          autoFocus
        />
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {decided ? (
          <span className="flex items-center gap-1.5 text-[13px] text-fg-muted">
            <Check size={14} className="text-ok" /> Decision: {decided.decision.replace("_", " ")}
          </span>
        ) : editing ? (
          <>
            <Button variant="primary" onClick={submitEdit}>
              Run with these arguments
            </Button>
            <Button variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </>
        ) : rejecting ? (
          <>
            <Button variant="danger" onClick={() => onDecide({ decision: "reject", message: reason || undefined })}>
              Confirm reject
            </Button>
            <Button variant="ghost" onClick={() => setRejecting(false)}>
              Cancel
            </Button>
          </>
        ) : (
          <>
            <Button variant="primary" onClick={() => onDecide({ decision: "approve" })} autoFocus={autoFocus} aria-label="Approve">
              <Check size={14} /> Approve <span className="rounded bg-white/15 px-1 text-[10.5px] font-normal">⏎</span>
            </Button>
            {item.approval === "ask" && (
              <Button onClick={() => onDecide({ decision: "approve_session" })} title="Don't ask again for this tool in this conversation">
                Always allow here
              </Button>
            )}
            <Button variant="ghost" onClick={() => setEditing(true)}>
              <Pencil size={13} /> Edit
            </Button>
            <Button variant="ghost" className="hover:!text-danger" onClick={() => setRejecting(true)} aria-label="Reject">
              <X size={14} /> Reject <span className="text-[11px] opacity-60">Esc</span>
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
