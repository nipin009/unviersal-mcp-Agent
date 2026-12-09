import { Bot, Pencil, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ApprovalRequest, Message, ToolInfo, ToolMessage } from "../api/types";
import { Markdown } from "./Markdown";
import { ToolCallCard } from "./ToolCallCard";
import { Spinner } from "./ui";

export function MessageList({
  messages,
  draft,
  running,
  pending,
  tools,
  onRetry,
}: {
  messages: Message[];
  draft: string;
  running: boolean;
  pending: ApprovalRequest | null;
  tools: Map<string, ToolInfo>;
  onRetry?: (content: string | null) => void; // null: same message again
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length, draft, pending]);

  const results = new Map<string, ToolMessage>();
  for (const m of messages) if (m.role === "tool") results.set(m.tool_call_id, m);
  const awaiting = new Set(pending?.requests.map((r) => r.tool_call_id) ?? []);
  const lastUser = messages.map((m) => m.role).lastIndexOf("user");
  const lastAnswer = messages.map((m) => m.role).lastIndexOf("assistant");
  const idle = !running && onRetry !== undefined;

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 px-4 py-6">
      {messages.map((m, i) => {
        if (m.role === "user") {
          if (i === lastUser && editing !== null)
            return (
              <form
                key={i}
                className="ml-auto flex max-w-[85%] flex-col gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!editing.trim()) return;
                  onRetry?.(editing.trim() === m.content ? null : editing.trim());
                  setEditing(null);
                }}
              >
                <textarea
                  className="min-h-20 w-[min(36rem,80vw)] rounded-2xl border border-indigo-300 bg-white px-4 py-2.5 text-[15px] dark:border-indigo-800 dark:bg-zinc-900"
                  value={editing}
                  autoFocus
                  onChange={(e) => setEditing(e.target.value)}
                  onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
                  aria-label="Edit message"
                />
                <div className="flex justify-end gap-2 text-sm">
                  <button type="button" className="rounded-lg px-3 py-1 text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800" onClick={() => setEditing(null)}>
                    Cancel
                  </button>
                  <button type="submit" className="rounded-lg bg-indigo-600 px-3 py-1 text-white hover:bg-indigo-500 disabled:opacity-50" disabled={!editing.trim()}>
                    Send
                  </button>
                </div>
              </form>
            );
          return (
            <div key={i} className="group flex items-start justify-end gap-1">
              {i === lastUser && idle && (
                <button
                  type="button"
                  className="mt-2 rounded p-1 text-zinc-400 opacity-0 group-hover:opacity-100 hover:text-zinc-700 focus:opacity-100 dark:hover:text-zinc-200"
                  onClick={() => setEditing(m.content)}
                  aria-label="Edit message"
                  title="Edit"
                >
                  <Pencil size={13} />
                </button>
              )}
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-indigo-600 px-4 py-2.5 text-[15px] whitespace-pre-wrap text-white">
                {m.content}
              </div>
            </div>
          );
        }
        if (m.role === "assistant")
          return (
            <div key={i} className="flex gap-3">
              <Avatar />
              <div className="min-w-0 flex-1 space-y-2" data-testid="assistant-message">
                {m.content && <Markdown text={m.content} />}
                {m.tool_calls.map((c) => (
                  <ToolCallCard
                    key={c.id}
                    call={c}
                    result={results.get(c.id)}
                    info={tools.get(c.name)}
                    awaitingApproval={awaiting.has(c.id)}
                    live={running && i > lastUser}
                  />
                ))}
                {i === lastAnswer && i > lastUser && idle && editing === null && (
                  <button
                    type="button"
                    className="flex items-center gap-1 rounded px-1 py-0.5 text-xs text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
                    onClick={() => onRetry?.(null)}
                    title="Answer this again"
                  >
                    <RotateCcw size={12} /> Regenerate
                  </button>
                )}
              </div>
            </div>
          );
        return null; // tool results are shown inside their call's card
      })}
      {(draft || running) && (
        <div className="flex gap-3">
          <Avatar />
          <div className="min-w-0 flex-1">
            {draft ? (
              <Markdown text={draft} />
            ) : (
              <div className="flex items-center gap-2 pt-1 text-sm text-zinc-500">
                <Spinner /> Working…
              </div>
            )}
          </div>
        </div>
      )}
      <div ref={bottom} />
    </div>
  );
}

function Avatar() {
  return (
    <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900">
      <Bot size={15} />
    </div>
  );
}
