import { Check } from "lucide-react";
import { useState } from "react";
import type { ApprovalDecision, ApprovalRequest, ApprovalRequestItem, Risk } from "../api/types";
import { serverName } from "../lib/serverMeta";
import { InputRequestItem } from "./InputRequestItem";
import { Button, splitToolName } from "./ui";

const RISK_NOTE: Record<Risk, string> = {
  read: "reads this.",
  write: "changes your data.",
  destructive: "deletes or overwrites data.",
  external_comm: "sends this to someone else.",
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

  function decide(id: string, d: ApprovalDecision) {
    const next = { ...decisions, [id]: d };
    setDecisions(next);
    if (items.length === 1) onSubmit(next); // single request: act immediately
  }

  return (
    <section aria-label="Approval" className="overflow-hidden rounded-[18px] bg-surface-1" data-testid="approval-panel">
      {items.length > 1 && <p className="px-6 pt-5 text-[16px] font-semibold text-fg max-sm:px-4">{items.length} actions need your answer</p>}
      <div className="divide-y divide-border">
        {items.map((r) =>
          r.kind === "input" ? (
            <div key={r.tool_call_id} className="p-4 sm:px-6 sm:py-5">
              <InputRequestItem item={r} decided={decisions[r.tool_call_id]} onDecide={(d) => decide(r.tool_call_id, d)} />
            </div>
          ) : (
            <ApprovalItem key={r.tool_call_id} item={r} autoFocus={r === items[0]} decided={decisions[r.tool_call_id]} onDecide={(d) => decide(r.tool_call_id, d)} />
          ),
        )}
      </div>
      {items.length > 1 && (
        <div className="flex items-center justify-end gap-2 border-t border-border px-4 py-4 sm:px-6">
          <span className="mr-auto text-[14px] text-fg-subtle">
            {Object.keys(decisions).length} of {items.length} decided
          </span>
          <Button variant="primary" disabled={!allDecided} onClick={() => onSubmit(decisions)}>
            Submit decisions
          </Button>
        </div>
      )}
    </section>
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
      className="flex flex-col gap-3 p-4 sm:px-6 sm:pt-5 sm:pb-6"
      onKeyDown={(e) => {
        if (e.key === "Escape" && !decided && !editing && !rejecting) {
          e.preventDefault();
          setRejecting(true);
        }
      }}
    >
      <div>
        <div className="flex items-start gap-3">
          <h3 className="display-type min-w-0 flex-1 text-[20px] leading-[1.2] break-words text-fg first-letter:uppercase">{item.title ?? tool}?</h3>
          {!editing && entries.length > 0 && (
            <button type="button" onClick={() => setRaw((r) => !r)} className="h-8 shrink-0 rounded-[10px] px-2 text-[14px] text-fg-muted transition-colors hover:bg-surface-2 hover:text-fg" aria-pressed={raw}>
              {raw ? "Plain" : "JSON"}
            </button>
          )}
        </div>
        <p className="mt-1 text-[15px] text-fg-muted">
          <span className="font-semibold text-fg">{serverName(srv)}</span> {RISK_NOTE[item.risk]} Nothing runs until you decide.
        </p>
      </div>

      {editing ? (
        <div className="space-y-2">
          <textarea
            className="h-48 w-full rounded-lg border border-border-strong bg-surface-2 p-2.5 font-mono text-[14px] text-fg focus:border-accent"
            value={text}
            autoFocus
            onChange={(e) => {
              setText(e.target.value);
              setParseError(null);
            }}
            aria-label="Edit arguments"
          />
          {parseError && <p className="text-[14px] text-danger">{parseError}</p>}
        </div>
      ) : raw || entries.length === 0 ? (
        <pre className="max-h-56 overflow-auto rounded-lg border border-border bg-surface-2 p-2.5 font-mono text-[14px] break-words whitespace-pre-wrap text-fg-muted">
          {JSON.stringify(item.args, null, 2)}
        </pre>
      ) : (
        <dl className="space-y-2 text-[15.5px] leading-normal">
          {entries.map(([k, v]) => {
            const value = typeof v === "string" ? v : JSON.stringify(v, null, 2);
            const block = value.length > 90 || value.includes("\n");
            return (
              <div key={k}>
                <dt className={`text-fg-muted first-letter:uppercase ${block ? "" : "float-left mr-1.5"}`}>{k.replace(/_/g, " ")}:</dt>
                <dd className="max-h-56 min-w-0 overflow-auto break-words whitespace-pre-wrap text-fg">{value}</dd>
              </div>
            );
          })}
        </dl>
      )}

      {rejecting && (
        <input
          className="h-11 w-full rounded-xl border border-border-strong bg-surface-1 px-3 text-[15px] text-fg focus:border-accent"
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

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {decided ? (
          <span className="flex items-center gap-1.5 text-[15px] text-fg-muted">
            <Check size={14} className="text-ok" /> Decision: {decided.decision.replace("_", " ")}
          </span>
        ) : editing ? (
          <>
            <Button variant="primary" size="lg" onClick={submitEdit}>
              Run with these arguments
            </Button>
            <Button size="lg" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </>
        ) : rejecting ? (
          <>
            <Button variant="danger" size="lg" onClick={() => onDecide({ decision: "reject", message: reason || undefined })}>
              Confirm reject
            </Button>
            <Button size="lg" onClick={() => setRejecting(false)}>
              Cancel
            </Button>
          </>
        ) : (
          <>
            <Button variant="primary" size="lg" onClick={() => onDecide({ decision: "approve" })} autoFocus={autoFocus} aria-label="Approve">
              Approve
            </Button>
            <Button size="lg" onClick={() => setEditing(true)}>
              Edit
            </Button>
            <Button size="lg" onClick={() => setRejecting(true)} aria-label="Reject" title="Reject (Esc)">
              Reject
            </Button>
            {item.approval === "ask" && (
              <Button variant="ghost" size="lg" className="!font-medium" onClick={() => onDecide({ decision: "approve_session" })} title="Don't ask again for this tool in this conversation">
                Always allow here
              </Button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
