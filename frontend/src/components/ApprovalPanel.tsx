import { ShieldAlert } from "lucide-react";
import { useState } from "react";
import type { ApprovalDecision, ApprovalRequest, ApprovalRequestItem } from "../api/types";
import { InputRequestItem } from "./InputRequestItem";
import { Button, RiskBadge, splitToolName } from "./ui";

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
    <div
      className="rounded-xl border border-amber-300 bg-amber-50/70 p-4 dark:border-amber-800 dark:bg-amber-950/30"
      data-testid="approval-panel"
    >
      <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-amber-900 dark:text-amber-200">
        <ShieldAlert size={16} />
        {items.length === 1
          ? items[0]?.kind === "input"
            ? "Confirmation requested"
            : "Approval required"
          : `${items.length} actions need approval`}
      </div>
      <div className="space-y-3">
        {items.map((r) =>
          r.kind === "input" ? (
            <InputRequestItem
              key={r.tool_call_id}
              item={r}
              decided={decisions[r.tool_call_id]}
              onDecide={(d) => decide(r.tool_call_id, d)}
            />
          ) : (
            <ApprovalItem
              key={r.tool_call_id}
              item={r}
              decided={decisions[r.tool_call_id]}
              onDecide={(d) => decide(r.tool_call_id, d)}
            />
          ),
        )}
      </div>
      {items.length > 1 && (
        <div className="mt-3 flex justify-end">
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
  onDecide,
}: {
  item: ApprovalRequestItem;
  decided: ApprovalDecision | undefined;
  onDecide: (d: ApprovalDecision) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [text, setText] = useState(JSON.stringify(item.args, null, 2));
  const [reason, setReason] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);
  const { server, tool } = splitToolName(item.tool);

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
    <div className="rounded-lg border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{item.title ?? tool}</span>
        <span className="text-xs text-zinc-500">{server || item.server}</span>
        <RiskBadge risk={item.risk} />
        <span className="text-xs text-zinc-500">· {item.reason}</span>
      </div>
      {editing ? (
        <div className="mt-2 space-y-2">
          <textarea
            className="h-48 w-full rounded-md border border-zinc-300 bg-zinc-50 p-2 font-mono text-xs dark:border-zinc-700 dark:bg-zinc-950"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setParseError(null);
            }}
            aria-label="Edit arguments"
          />
          {parseError && <p className="text-xs text-red-600">{parseError}</p>}
        </div>
      ) : (
        <pre className="mt-2 max-h-56 overflow-auto rounded-md bg-zinc-50 p-2 font-mono text-xs whitespace-pre-wrap break-words dark:bg-zinc-950">
          {JSON.stringify(item.args, null, 2)}
        </pre>
      )}
      {rejecting && (
        <input
          className="mt-2 w-full rounded-md border border-zinc-300 bg-white px-2 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-950"
          placeholder="Tell the agent why (optional)"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          autoFocus
        />
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        {decided ? (
          <span className="text-sm text-zinc-600 dark:text-zinc-400">Decision: {decided.decision.replace("_", " ")}</span>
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
            <Button variant="primary" onClick={() => onDecide({ decision: "approve" })}>
              Approve
            </Button>
            {item.approval === "ask" && (
              <Button onClick={() => onDecide({ decision: "approve_session" })} title="Don't ask again for this tool in this conversation">
                Always allow here
              </Button>
            )}
            <Button onClick={() => setEditing(true)}>Edit</Button>
            <Button variant="ghost" onClick={() => setRejecting(true)}>
              Reject
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
