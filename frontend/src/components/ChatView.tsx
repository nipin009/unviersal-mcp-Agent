import { ArrowUp, Brain, Paperclip, Server, Square } from "lucide-react";
import { type KeyboardEvent, useRef, useState } from "react";
import type { ModelOption, ToolInfo } from "../api/types";
import { useThread } from "../hooks/useThread";
import { ApprovalPanel } from "./ApprovalPanel";
import { ACCEPT, AttachmentBar, useAttachments } from "./Attachments";
import { MessageList } from "./MessageList";
import { ModelPicker } from "./ModelPicker";
import { Button, Spinner } from "./ui";

const SUGGESTIONS = [
  "What time is it in Tokyo and New York right now?",
  "List the files in my workspace and summarize them.",
  "Save a note with three ideas for a weekend project.",
  "Find a free 45-minute slot next Monday between my 10:00-11:30 and 14:00-16:00 meetings.",
];

export function ChatView({
  threadId,
  title,
  model,
  models,
  defaultModel,
  onModelChange,
  tools,
  onOpenServers,
  onOpenMemory,
  onRunFinished,
}: {
  threadId: string;
  title: string;
  model: string | null;
  models: ModelOption[];
  defaultModel: string | null;
  onModelChange: (model: string | null) => Promise<void>;
  tools: Map<string, ToolInfo>;
  onOpenServers: () => void;
  onOpenMemory: () => void;
  onRunFinished: () => void;
}) {
  const { view, send, answer, stop, retry } = useThread(threadId, onRunFinished);
  const [text, setText] = useState("");
  const [dragging, setDragging] = useState(false);
  const files = useRef<HTMLInputElement>(null);
  const att = useAttachments(threadId);
  const blocked = view.running || view.pending !== null;

  function submit(value = text) {
    const content = value.trim();
    if (!content || blocked) return;
    setText("");
    void send(content);
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  return (
    <div
      className="flex h-full min-w-0 flex-1 flex-col"
      data-testid="chat"
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragging(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (e.dataTransfer.files.length) void att.upload(e.dataTransfer.files);
      }}
      data-state={view.loading ? "loading" : view.pending ? "awaiting_approval" : view.running ? "running" : "idle"}
    >
      <header className="flex items-center justify-between border-b border-zinc-200 bg-white/80 px-4 py-2.5 backdrop-blur dark:border-zinc-800 dark:bg-zinc-900/80">
        <h1 className="truncate text-sm font-medium">{title}</h1>
        <div className="flex items-center gap-1">
          <ModelPicker models={models} defaultId={defaultModel} value={model} disabled={blocked} onChange={onModelChange} />
          <Button variant="ghost" onClick={onOpenMemory}>
            <Brain size={15} /> Memory
          </Button>
          <Button variant="ghost" onClick={onOpenServers}>
            <Server size={15} /> Servers
          </Button>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto">
        {view.loading ? (
          <div className="flex h-full items-center justify-center">
            <Spinner />
          </div>
        ) : view.messages.length === 0 && !view.running ? (
          <div className="mx-auto flex h-full max-w-2xl flex-col items-center justify-center gap-6 px-4">
            <div className="text-center">
              <h2 className="text-xl font-semibold">What can I do for you?</h2>
              <p className="mt-1 text-sm text-zinc-500">
                I can use {tools.size} tools across your connected MCP servers. Risky actions wait for your approval.
              </p>
            </div>
            <div className="grid w-full gap-2 sm:grid-cols-2">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => submit(s)}
                  className="rounded-xl border border-zinc-200 bg-white p-3 text-left text-sm text-zinc-700 hover:border-indigo-300 hover:bg-indigo-50/40 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:border-indigo-800"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <MessageList
            messages={view.messages}
            draft={view.draft}
            running={view.running}
            pending={view.pending}
            tools={tools}
            onRetry={(content) => void retry(content)}
          />
        )}
      </div>

      <div className="mx-auto w-full max-w-3xl space-y-3 px-4 pb-4">
        {view.error && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
            {view.error}
          </div>
        )}
        {view.pending && <ApprovalPanel key={view.pending.requests[0]?.tool_call_id} request={view.pending} onSubmit={answer} />}
        <AttachmentBar docs={att.docs} error={att.error} onRemove={(id) => void att.remove(id)} onDismissError={att.clearError} />
        {dragging && (
          <div className="rounded-2xl border-2 border-dashed border-indigo-400 bg-indigo-50/60 p-4 text-center text-sm text-indigo-700 dark:bg-indigo-950/30 dark:text-indigo-300">
            Drop files to chat with them: PDFs, photos and pictures, Word, PowerPoint, Excel, text
          </div>
        )}
        <div className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-indigo-400 focus-within:ring-2 focus-within:ring-indigo-500/15 dark:border-zinc-700 dark:bg-zinc-900">
          <input
            ref={files}
            type="file"
            accept={ACCEPT}
            multiple
            hidden
            data-testid="file-input"
            onChange={(e) => {
              if (e.target.files?.length) void att.upload(e.target.files);
              e.target.value = "";
            }}
          />
          <Button variant="ghost" className="h-9 w-9 rounded-xl p-0" onClick={() => files.current?.click()} aria-label="Attach files" title="Attach files or pictures">
            <Paperclip size={17} />
          </Button>
          <textarea
            className="max-h-48 min-h-[40px] flex-1 resize-none bg-transparent px-2 py-2 text-[15px] outline-none placeholder:text-zinc-400"
            rows={1}
            placeholder={
              view.pending
                ? "Answer the approval request above first"
                : att.docs.some((d) => d.status === "ready")
                  ? "Ask about your files and pictures, or anything else…"
                  : "Ask Nexus to do something…"
            }
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
            onPaste={(e) => {
              // A pasted screenshot or copied picture is uploaded like an attachment.
              const pasted = Array.from(e.clipboardData.files);
              if (pasted.length) {
                e.preventDefault();
                void att.upload(pasted);
              }
            }}
            disabled={view.pending !== null}
            aria-label="Message"
          />
          {view.running ? (
            <Button variant="primary" className="h-9 w-9 rounded-xl p-0" onClick={() => void stop()} aria-label="Stop" title="Stop">
              <Square size={13} className="fill-current" />
            </Button>
          ) : (
            <Button variant="primary" className="h-9 w-9 rounded-xl p-0" onClick={() => submit()} disabled={blocked || !text.trim()} aria-label="Send">
              <ArrowUp size={17} />
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
