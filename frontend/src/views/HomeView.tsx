import { useRef, useState } from "react";
import { flushSync } from "react-dom";
import type { ModelOption } from "../api/types";
import { ModelPicker } from "../components/ModelPicker";
import { Composer, type ComposerHandle } from "../components/chat/Composer";
import { EmptyChat } from "../components/chat/EmptyChat";
import { MessageList } from "../components/chat/MessageList";
import { StatusLine } from "../components/chat/StatusLine";
import { MobileTopBar } from "../components/shell/ShellContext";

/** What a conversation opens with when it was started from the home page. */
export interface ChatStart {
  send?: string; // sent right away
  draft?: string; // typed but not sent yet
  files?: File[];
}

/** The first page after signing in: a conversation that is made once there is something in it. */
export function HomeView({
  connected,
  toolCount,
  models,
  defaultModel,
  model,
  onModelChange,
  onStart,
  onOpenIntegrations,
}: {
  connected: string[];
  toolCount: number;
  models: ModelOption[];
  defaultModel: string | null;
  model: string | null;
  onModelChange: (model: string | null) => Promise<void>;
  onStart: (start: ChatStart) => Promise<boolean>;
  onOpenIntegrations: () => void;
}) {
  const composer = useRef<ComposerHandle>(null);
  const [sending, setSending] = useState<string | null>(null);
  async function start(s: ChatStart) {
    // The question shows at once, while the conversation is being made.
    if (s.send) setSending(s.send);
    if ((await onStart(s)) || !s.send) return;
    // Couldn't be started: the words go back into the box.
    flushSync(() => setSending(null));
    composer.current?.fill(s.send);
  }
  const attach = (files: File[]) => void start({ files, draft: composer.current?.text() });
  const box = (
    <Composer
      ref={composer}
      running={sending !== null}
      awaitingApproval={false}
      started={sending !== null}
      hasDocs={false}
      toolCount={toolCount}
      serverCount={connected.length}
      attachments={null}
      modelPicker={<ModelPicker models={models} defaultId={defaultModel} value={model} disabled={sending !== null} onChange={onModelChange} />}
      onSend={(text) => void start({ send: text })}
      onStop={() => undefined}
      onFiles={attach}
      onEditLast={() => undefined}
      onOpenIntegrations={onOpenIntegrations}
    />
  );
  if (sending !== null)
    return (
      <div className="flex h-full min-w-0 flex-1 flex-col" data-testid="home">
        <MobileTopBar />
        <div className="min-h-0 flex-1 overflow-y-auto">
          <MessageList
            messages={[{ id: null, role: "user", content: sending }]}
            draft=""
            running
            pending={null}
            tools={new Map()}
            status={<StatusLine phase={{ kind: "thinking", stage: "preparing" }} tools={new Map()} />}
            editSignal={0}
            timings={{}}
            now={0}
            onAnswer={() => undefined}
            onInspect={() => undefined}
          />
        </div>
        <div className="mx-auto w-full max-w-[720px] shrink-0 px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-6">{box}</div>
      </div>
    );
  return (
    <div
      className="flex h-full min-w-0 flex-1 flex-col"
      data-testid="home"
      onDragOver={(e) => e.dataTransfer.types.includes("Files") && e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        if (e.dataTransfer.files.length) attach(Array.from(e.dataTransfer.files));
      }}
    >
      <MobileTopBar />
      <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
        <EmptyChat connected={connected} onDraft={(text) => composer.current?.fill(text)}>
          {box}
        </EmptyChat>
      </div>
    </div>
  );
}
