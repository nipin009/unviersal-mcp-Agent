import { ArrowDown, FileUp, PanelRight, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ModelOption, ToolInfo } from "../../api/types";
import { useThread, type Phase } from "../../hooks/useThread";
import { AttachmentBar, useAttachments } from "../Attachments";
import type { ChatStart } from "../../views/HomeView";
import { ModelPicker } from "../ModelPicker";
import { MobileTopBar } from "../shell/ShellContext";
import { Button, Callout, IconButton, Skeleton } from "../ui";
import { Composer, type ComposerHandle } from "./Composer";
import { EmptyChat } from "./EmptyChat";
import { Inspector } from "./Inspector";
import { StatusLine } from "./StatusLine";
import { MessageList } from "./MessageList";

const STARTING: Phase = { kind: "thinking", stage: "preparing" };

export function ChatView({
  threadId,
  title,
  fresh,
  start,
  model,
  models,
  defaultModel,
  onModelChange,
  tools,
  connected,
  onRunningChange,
  onRunFinished,
  onOpenIntegrations,
}: {
  threadId: string;
  title: string;
  fresh: boolean; // just created here, so known to be empty
  start?: ChatStart; // what the home page made this conversation for
  model: string | null;
  models: ModelOption[];
  defaultModel: string | null;
  onModelChange: (model: string | null) => Promise<void>;
  tools: Map<string, ToolInfo>;
  connected: string[];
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
  const loading = view.loading && !fresh;
  const starting = start?.send !== undefined && view.messages.length === 0 && !view.error; // about to be sent
  const empty = view.messages.length === 0 && !view.running && !loading && !starting;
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

  // Started from the home page: send or attach what was given there, once the chat is ready.
  const begun = useRef(false);
  useEffect(() => {
    if (!start || begun.current || view.loading) return;
    begun.current = true;
    if (start.draft) composer.current?.fill(start.draft);
    if (start.files) void att.upload(start.files);
    if (start.send) sendText(start.send);
  }, [start, view.loading]); // eslint-disable-line react-hooks/exhaustive-deps

  // A message the server refused (no questions left, a run still going) isn't lost.
  useEffect(() => {
    if (view.unsent && !view.loading && !composer.current?.text()) composer.current?.fill(view.unsent);
  }, [view.unsent, view.loading]);

  // The message box sits under the headline of a new chat, and below the thread after that.
  const dock = (
        <div className="space-y-3">
          {view.error && (
            <Callout
              tone="danger"
              action={
                <div className="flex shrink-0 items-center gap-1">
                  {!view.running && !view.limited && view.messages.some((m) => m.role === "user") && (
                    <Button size="sm" variant="secondary" onClick={() => void retry(null)}>
                      <RotateCcw size={12} /> Retry
                    </Button>
                  )}
                  <IconButton label="Dismiss" size="sm" onClick={dismissError}>
                    <X size={13} />
                  </IconButton>
                </div>
              }
            >
              {!view.limited && <span className="font-medium">Something went wrong.</span>} <span className="text-fg-muted">{view.error}</span>
            </Callout>
          )}
          <Composer
            ref={composer}
            running={view.running || starting}
            awaitingApproval={view.pending !== null}
            started={!empty}
            hasDocs={att.docs.some((d) => d.status === "ready")}
            toolCount={tools.size}
            serverCount={connected.length}
            attachments={<AttachmentBar docs={att.docs} error={att.error} onRemove={(id) => void att.remove(id)} onDismissError={att.clearError} />}
            modelPicker={<ModelPicker models={models} defaultId={defaultModel} value={model} disabled={blocked} ownData={view.ownData} onChange={onModelChange} />}
            onSend={sendText}
            onStop={() => void stop()}
            onFiles={(f) => void att.upload(f)}
            onEditLast={() => setEditSignal((n) => n + 1)}
            onOpenIntegrations={onOpenIntegrations}
          />
        </div>
  );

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
      <MobileTopBar />
      <h1 className="sr-only">{title}</h1>
      {!empty && (
        <div className="absolute top-3 right-3 z-10 max-md:top-[60px]">
          <IconButton label={inspector ? "Close inspector" : "Open inspector"} shortcut="⌘." side="left" onClick={() => setInspector((o) => !o)} aria-pressed={inspector} className={inspector ? "!bg-surface-2 !text-fg" : "bg-bg"}>
            <PanelRight size={15} />
          </IconButton>
        </div>
      )}

      <div ref={scroller} onScroll={onScroll} className="relative min-h-0 flex-1 overflow-y-auto [overflow-anchor:none]">
        {loading ? (
          <MessagesSkeleton />
        ) : empty ? (
          <EmptyChat connected={connected} onDraft={(text) => composer.current?.fill(text)}>
            {dock}
          </EmptyChat>
        ) : (
          <MessageList
            messages={starting ? [{ id: null, role: "user", content: start.send! }] : view.messages}
            draft={view.draft}
            running={view.running || starting}
            pending={view.pending}
            tools={tools}
            editSignal={editSignal}
            timings={view.timings}
            now={now}
            onAnswer={answer}
            onInspect={(id) => setSelectedStep(id)}
            onPick={(line) => composer.current?.insert(line)}
            status={<StatusLine phase={starting ? STARTING : phase} tools={tools} />}
            onRetry={(content) => {
              follow.current = true;
              void retry(content);
            }}
          />
        )}
      </div>

      {!empty && (
      <div className="relative mx-auto w-full max-w-[720px] shrink-0 px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-6">
        {!atBottom && (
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
              <ArrowDown size={12} /> {view.running ? "Follow the answer" : "Jump to latest"}
            </Button>
          </div>
        )}
        {dock}
      </div>
      )}

      {dragging && (
        <div className="pointer-events-none absolute inset-3 z-30 flex animate-fade-in flex-col items-center justify-center gap-3 rounded-2xl border-[2.5px] border-dashed border-accent bg-bg/90">
          <div className="bead bead-changed">
            <FileUp size={17} />
          </div>
          <p className="text-[13px] font-medium text-fg">Drop files to chat with them</p>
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
    <div className="mx-auto w-full max-w-[720px] px-4 pt-11 sm:px-6" aria-label="Loading conversation">
      <Skeleton className="mb-7 h-8 w-3/5 !rounded-xl" />
      {[44, 60, 52].map((w) => (
        <div key={w} className="mb-6 flex items-center gap-[18px]">
          <Skeleton className="size-9 !rounded-full" />
          <Skeleton className="h-4" style={{ width: `${w}%` }} />
        </div>
      ))}
    </div>
  );
}
