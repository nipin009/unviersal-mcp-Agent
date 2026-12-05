import { Bot } from "lucide-react";
import { useEffect, useRef } from "react";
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
}: {
  messages: Message[];
  draft: string;
  running: boolean;
  pending: ApprovalRequest | null;
  tools: Map<string, ToolInfo>;
}) {
  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length, draft, pending]);

  const results = new Map<string, ToolMessage>();
  for (const m of messages) if (m.role === "tool") results.set(m.tool_call_id, m);
  const awaiting = new Set(pending?.requests.map((r) => r.tool_call_id) ?? []);
  const lastUser = messages.map((m) => m.role).lastIndexOf("user");

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 px-4 py-6">
      {messages.map((m, i) => {
        if (m.role === "user")
          return (
            <div key={i} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-indigo-600 px-4 py-2.5 text-[15px] whitespace-pre-wrap text-white">
                {m.content}
              </div>
            </div>
          );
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
