import { ArrowDown, FileUp, PanelRight, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ModelOption, ToolInfo } from "../../api/types";
import { useThread } from "../../hooks/useThread";
import { AttachmentBar, useAttachments } from "../Attachments";
import { ModelPicker } from "../ModelPicker";
import { MobileMenuButton } from "../shell/ShellContext";
import { Badge, Button, Callout, IconButton, Skeleton, StatusDot } from "../ui";
import { Composer, ComposerHint, type ComposerHandle } from "./Composer";
import { EmptyChat } from "./EmptyChat";
import { Inspector } from "./Inspector";
import { StatusLine } from "./StatusLine";
import { MessageList } from "./MessageList";

export function ChatView({
  threadId,
  title,
  model,
  models,
  defaultModel,
  onModelChange,
  tools,
  connected,
  userName,
  onRunningChange,
  onRunFinished,
  onOpenIntegrations,
}: {
  threadId: string;
  title: string;
  model: string | null;
  models: ModelOption[];
  defaultModel: string | null;
  onModelChange: (model: string | null) => Promise<void>;
  tools: Map<string, ToolInfo>;
  connected: string[];
  userName: string;
  onRunningChange: (running: boolean) => void;
  onRunFinished: () => void;
  onOpenIntegrations: () => void;
}) {
  const { view, phase, send, answer, stop, retry, dismissError } = useThread(threadId, onRunFinished);
  const [inspector, setInspector] = useState(() => localStorage.getItem("nexus.inspector") === "open");
  const [selectedStep, setSelectedStep] = useState<string | null>(null);
  const now = useNow(view.activeCalls.length > 0);
  useEffect(() => localStorage.setItem("nexus.inspector", inspector ? "open" : "closed"), [inspector]);
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key === ".") {
        e.preventDefault();
        setInspector((o) => !o);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const [dragging, setDragging] = useState(false);
  const [editSignal, setEditSignal] = useState(0);
  const composer = useRef<ComposerHandle>(null);
  const att = useAttachments(threadId);
  const blocked = view.running || view.pending !== null;
  const empty = view.messages.length === 0 && !view.running;
  const state = view.loading ? "loading" : view.pending ? "awaiting_approval" : view.running ? "running" : "idle";
  useEffect(() => onRunningChange(view.running), [view.running]); // eslint-disable-line react-hooks/exhaustive-deps

  // Follow new content only while the reader is at the bottom; otherwise offer a jump.
  const scroller = useRef<HTMLDivElement>(null);
  const [atBottom, setAtBottom] = useState(true);
  const follow = useRef(true);
  const toBottom = useCallback((smooth = false) => {
    const el = scroller.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }, []);
  useLayoutEffect(() => {
    if (follow.current) toBottom();
  }, [view.messages, view.draft, view.pending, view.running, view.loading, toBottom]);

  function onScroll() {
    const el = scroller.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    follow.current = near;
    setAtBottom(near);
  }

  function sendText(text: string) {
    follow.current = true;
    void send(text);
  }

  return (
    <div className="flex h-full min-w-0 flex-1">
    <div
      className="relative flex h-full min-w-0 flex-1 flex-col"
      data-testid="chat"
      data-state={state}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (e.dataTransfer.files.length) void att.upload(e.dataTransfer.files);
      }}
    >
      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border px-4 sm:px-5">
        <MobileMenuButton />
        <h1 className="min-w-0 truncate text-[14px] font-medium text-fg">{title}</h1>
        {state === "running" && (
          <Badge tone="accent">
            <StatusDot tone="accent" pulse /> Working
          </Badge>
        )}
        {state === "awaiting_approval" && (
          <Badge tone="warn">
            <StatusDot tone="warn" /> Needs approval
          </Badge>
        )}
        <div className="flex-1" />
        <IconButton label={inspector ? "Close inspector" : "Open inspector"} shortcut="⌘." onClick={() => setInspector((o) => !o)} aria-pressed={inspector} className={inspector ? "!bg-surface-2 !text-fg" : ""}>
          <PanelRight size={16} />
        </IconButton>
      </header>

      <div ref={scroller} onScroll={onScroll} className="relative min-h-0 flex-1 overflow-y-auto [overflow-anchor:none]">
        {view.loading ? (
          <MessagesSkeleton />
        ) : empty ? (
          <EmptyChat
            name={userName}
            connected={connected}
            toolCount={tools.size}
            onPick={sendText}
            onOpenIntegrations={onOpenIntegrations}
          />
        ) : (
          <MessageList
            messages={view.messages}
            draft={view.draft}
            running={view.running}
            pending={view.pending}
            tools={tools}
            editSignal={editSignal}
            timings={view.timings}
            now={now}
            onAnswer={answer}
            onInspect={(id) => setSelectedStep(id)}
            onPick={(line) => composer.current?.insert(line)}
            status={<StatusLine phase={phase} tools={tools} />}
            onRetry={(content) => {
              follow.current = true;
              void retry(content);
            }}
          />
        )}
      </div>

      <div className="relative mx-auto w-full max-w-[760px] shrink-0 px-3 pb-[max(1rem,env(safe-area-inset-bottom))] sm:px-5">
        {!atBottom && !empty && (
          <div className="pointer-events-none absolute -top-12 left-0 flex w-full justify-center">
            <Button
              variant="secondary"
              size="sm"
              className="pointer-events-auto animate-rise-in !rounded-full shadow-[var(--shadow-pop)]"
              onClick={() => {
                follow.current = true;
                toBottom(true);
              }}
            >
              <ArrowDown size={13} /> {view.running ? "Follow the answer" : "Jump to latest"}
            </Button>
          </div>
        )}
        <div className="space-y-3">
          {view.error && (
            <Callout
              tone="danger"
              action={
                <div className="flex shrink-0 items-center gap-1">
                  {!view.running && view.messages.some((m) => m.role === "user") && (
                    <Button size="sm" variant="secondary" onClick={() => void retry(null)}>
                      <RotateCcw size={13} /> Retry
                    </Button>
                  )}
                  <IconButton label="Dismiss" size="sm" onClick={dismissError}>
                    <X size={14} />
                  </IconButton>
                </div>
              }
            >
              <span className="font-medium">Something went wrong.</span> <span className="text-fg-muted">{view.error}</span>
            </Callout>
          )}
          <Composer
            ref={composer}
            running={view.running}
            awaitingApproval={view.pending !== null}
            hasDocs={att.docs.some((d) => d.status === "ready")}
            toolCount={tools.size}
            serverCount={connected.length}
            attachments={<AttachmentBar docs={att.docs} error={att.error} onRemove={(id) => void att.remove(id)} onDismissError={att.clearError} />}
            modelPicker={<ModelPicker models={models} defaultId={defaultModel} value={model} disabled={blocked} onChange={onModelChange} />}
            onSend={sendText}
            onStop={() => void stop()}
            onFiles={(f) => void att.upload(f)}
            onEditLast={() => setEditSignal((n) => n + 1)}
            onOpenIntegrations={onOpenIntegrations}
          />
        </div>
        <ComposerHint />
      </div>

      {dragging && (
        <div className="pointer-events-none absolute inset-3 z-30 flex animate-fade-in flex-col items-center justify-center gap-3 rounded-3xl border-2 border-dashed border-accent/60 bg-bg/85 backdrop-blur-sm">
          <div className="flex size-12 items-center justify-center rounded-2xl bg-accent-soft text-accent-fg">
            <FileUp size={22} />
          </div>
          <p className="text-[15px] font-medium text-fg">Drop files to chat with them</p>
          <p className="text-[13px] text-fg-muted">PDFs, pictures, Word, PowerPoint, Excel and text files</p>
        </div>
      )}
    </div>
    {inspector && (
      <>
        <div className="fixed inset-0 z-30 animate-fade-in bg-overlay lg:hidden" onClick={() => setInspector(false)} aria-hidden />
        <div className="fixed inset-y-0 right-0 z-40 w-full max-w-[380px] animate-slide-in-right border-l border-border shadow-[var(--shadow-pop)] lg:static lg:z-auto lg:w-[340px] lg:max-w-none lg:shrink-0 lg:shadow-none xl:w-[380px]">
          <Inspector
            messages={view.messages}
            timings={view.timings}
            tools={tools}
            pending={view.pending}
            running={view.running}
            docs={att.docs}
            selected={selectedStep}
            now={now}
            onSelect={setSelectedStep}
            onClose={() => setInspector(false)}
          />
        </div>
      </>
    )}
    </div>
  );
}

/** A clock that ticks while something is running (live step durations). */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 200);
    return () => clearInterval(t);
  }, [active]);
  return active ? now : Date.now();
}

function MessagesSkeleton() {
  return (
    <div className="mx-auto w-full max-w-[760px] space-y-8 px-5 pt-8" aria-label="Loading conversation">
      <div className="flex justify-end">
        <Skeleton className="h-10 w-2/5 !rounded-[20px]" />
      </div>
      <div className="flex gap-3.5">
        <Skeleton className="size-6 !rounded-md" />
        <div className="flex-1 space-y-2.5">
          <Skeleton className="h-3.5 w-11/12" />
          <Skeleton className="h-3.5 w-4/5" />
          <Skeleton className="h-3.5 w-3/5" />
        </div>
      </div>
      <div className="flex justify-end">
        <Skeleton className="h-10 w-1/3 !rounded-[20px]" />
      </div>
    </div>
  );
}
