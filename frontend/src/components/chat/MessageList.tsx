import { fmtMessageTime } from "../../lib/format";
import { Pencil, RotateCcw } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import type { ApprovalDecision, ApprovalRequest, Message, ToolCall, ToolInfo, ToolMessage } from "../../api/types";
import type { StepTiming } from "../../hooks/useThread";
import { ApprovalPanel } from "../ApprovalPanel";
import { Logo } from "../shell/Logo";
import { Button, IconButton } from "../ui";
import { StepGroup } from "./RunSteps";
import { buildStep } from "./steps";
import { CopyButton } from "./CopyButton";
import { Markdown } from "./Markdown";
import { Outputs } from "./Outputs";

type Assistant = Extract<Message, { role: "assistant" }>;
type User = Extract<Message, { role: "user" }>;

interface Turn {
  user: User | null;
  userIndex: number;
  replies: { m: Assistant; i: number }[];
}

/** Messages grouped as turns: a user message and everything the agent did to answer it. */
function turnsOf(messages: Message[]): Turn[] {
  const turns: Turn[] = [];
  messages.forEach((m, i) => {
    if (m.role === "user") turns.push({ user: m, userIndex: i, replies: [] });
    else if (m.role === "assistant") {
      if (!turns.length) turns.push({ user: null, userIndex: -1, replies: [] });
      turns[turns.length - 1]!.replies.push({ m, i });
    }
  });
  return turns;
}

export function MessageList({
  messages,
  draft,
  running,
  pending,
  tools,
  status,
  editSignal,
  timings,
  now,
  onRetry,
  onAnswer,
  onInspect,
  onPick,
}: {
  messages: Message[];
  draft: string;
  running: boolean;
  pending: ApprovalRequest | null;
  tools: Map<string, ToolInfo>;
  status: ReactNode; // shown while the agent works and nothing streams yet
  editSignal: number; // increments to start editing the last message (↑ in the composer)
  timings: Record<string, StepTiming>;
  now: number; // re-render clock for running steps
  onRetry?: (content: string | null) => void; // null: same message again
  onAnswer: (decisions: Record<string, ApprovalDecision>) => void;
  onInspect: (callId: string) => void;
  onPick?: (line: string) => void; // a result card was clicked: add it to the message box
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const results = new Map<string, ToolMessage>();
  for (const m of messages) if (m.role === "tool") results.set(m.tool_call_id, m);
  const awaiting = new Set(pending?.requests.map((r) => r.tool_call_id) ?? []);
  const turns = turnsOf(messages);
  const idle = !running && onRetry !== undefined;
  const lastTurn = turns[turns.length - 1];

  useEffect(() => {
    if (editSignal && idle && lastTurn?.user) setEditing(lastTurn.user.content);
  }, [editSignal]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="mx-auto w-full max-w-[760px] px-5 pt-8 pb-6">
      {turns.map((turn, ti) => {
        const last = ti === turns.length - 1;
        const answerText = turn.replies.map((r) => r.m.content).filter(Boolean).join("\n\n");
        const answeredAt = turn.replies[turn.replies.length - 1]?.m.at;
        const live = running && last;
        return (
          <section key={turn.userIndex >= 0 ? turn.userIndex : `t${ti}`} className="mb-8 last:mb-0">
            {turn.user &&
              (last && editing !== null ? (
                <EditBox
                  initial={editing}
                  onCancel={() => setEditing(null)}
                  onSend={(text) => {
                    onRetry?.(text === turn.user!.content ? null : text);
                    setEditing(null);
                  }}
                />
              ) : (
                <UserMessage text={turn.user.content} at={turn.user.at} canEdit={last && idle} onEdit={() => setEditing(turn.user!.content)} />
              ))}

            {(turn.replies.length > 0 || (live && (draft || status)) || (last && pending)) && (
              <div className="mt-5 flex gap-3.5">
                <div className="pt-0.5">
                  <Logo size={24} className={live && !draft ? "animate-pulse" : ""} />
                </div>
                <div className="min-w-0 flex-1 space-y-3" data-testid="turn-answer">
                  {segmentsOf(turn).map((seg) =>
                    seg.kind === "text" ? (
                      <div key={seg.key} data-testid="assistant-message">
                        <Markdown text={seg.text} />
                      </div>
                    ) : (
                      <StepGroup
                        key={seg.key}
                        live={live}
                        onInspect={onInspect}
                        steps={seg.calls.map((c) => buildStep(c, results.get(c.id), tools.get(c.name), timings[c.id], awaiting.has(c.id), live, now))}
                      />
                    ),
                  )}
                  <Outputs onPick={onPick} results={turn.replies.flatMap((r) => r.m.tool_calls.map((c) => results.get(c.id)).filter((t) => t !== undefined))} />
                  {last && pending && <ApprovalPanel key={pending.requests[0]?.tool_call_id} request={pending} onSubmit={onAnswer} />}
                  {live && draft && (
                    <div className="streaming">
                      <Markdown text={draft} />
                    </div>
                  )}
                  {live && !draft && !pending && status}
                  {!live && answerText && (
                    <div className="-ml-1.5 flex items-center gap-0.5 pt-0.5 opacity-70 transition-opacity hover:opacity-100">
                      <CopyButton text={answerText} label="Copy answer" />
                      {answeredAt && <MessageTime at={answeredAt} />}
                      {last && idle && editing === null && (
                        <Button variant="ghost" size="sm" className="text-fg-subtle" onClick={() => onRetry?.(null)} aria-label="Regenerate">
                          <RotateCcw size={13} /> Regenerate
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}

type Segment = { kind: "text"; key: string; text: string } | { kind: "steps"; key: string; calls: ToolCall[] };

/** A turn's replies as text blocks and step groups; calls in a row form one group. */
function segmentsOf(turn: Turn): Segment[] {
  const out: Segment[] = [];
  for (const { m, i } of turn.replies) {
    if (m.content) out.push({ kind: "text", key: `t${i}`, text: m.content });
    if (m.tool_calls.length) {
      const prev = out[out.length - 1];
      if (prev?.kind === "steps") prev.calls.push(...m.tool_calls);
      else out.push({ kind: "steps", key: `s${i}`, calls: [...m.tool_calls] });
    }
  }
  return out;
}

function MessageTime({ at }: { at: string }) {
  const label = fmtMessageTime(at);
  if (!label) return null;
  return (
    <time dateTime={at} title={new Date(at).toLocaleString([], { dateStyle: "full", timeStyle: "medium" })} className="px-1.5 text-[12px] text-fg-subtle tabular-nums">
      {label}
    </time>
  );
}

function UserMessage({ text, at, canEdit, onEdit }: { text: string; at?: string; canEdit: boolean; onEdit: () => void }) {
  return (
    <div className="group flex animate-rise-in items-start justify-end gap-1">
      <div className="mt-1.5 flex items-center opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
        {at && <MessageTime at={at} />}
        <CopyButton text={text} label="Copy message" />
        {canEdit && (
          <IconButton label="Edit message" size="sm" onClick={onEdit}>
            <Pencil size={13} />
          </IconButton>
        )}
      </div>
      <div className="max-w-[82%] rounded-[20px] rounded-br-md border border-border bg-surface-2 px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap text-fg">
        {text}
      </div>
    </div>
  );
}

function EditBox({ initial, onSend, onCancel }: { initial: string; onSend: (text: string) => void; onCancel: () => void }) {
  const [text, setText] = useState(initial);
  return (
    <form
      className="ml-auto flex w-full max-w-[82%] animate-scale-in flex-col gap-2 rounded-[20px] border border-accent/40 bg-surface-1 p-2 shadow-[0_0_0_4px_var(--c-accent-soft)]"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) onSend(text.trim());
      }}
    >
      <textarea
        className="min-h-20 w-full resize-y bg-transparent px-2 py-1.5 text-[15px] leading-relaxed text-fg outline-none"
        value={text}
        autoFocus
        onFocus={(e) => e.currentTarget.setSelectionRange(text.length, text.length)}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") onCancel();
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (text.trim()) onSend(text.trim());
          }
        }}
        aria-label="Edit message"
      />
      <div className="flex items-center justify-end gap-2">
        <span className="mr-auto pl-2 text-[11.5px] text-fg-subtle">Replaces the last message and its answer</span>
        <Button variant="ghost" size="sm" onClick={onCancel}>
          Cancel
        </Button>
        <Button variant="primary" size="sm" type="submit" disabled={!text.trim()}>
          Send
        </Button>
      </div>
    </form>
  );
}
