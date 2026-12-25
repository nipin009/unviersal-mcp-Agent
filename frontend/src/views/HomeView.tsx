import { useRef } from "react";
import type { ModelOption } from "../api/types";
import { ModelPicker } from "../components/ModelPicker";
import { Composer, type ComposerHandle } from "../components/chat/Composer";
import { EmptyChat } from "../components/chat/EmptyChat";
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
  async function start(s: ChatStart) {
    // Couldn't be started: the words go back into the box.
    if (!(await onStart(s)) && s.send) composer.current?.fill(s.send);
  }
  const attach = (files: File[]) => void start({ files, draft: composer.current?.text() });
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
          <Composer
            ref={composer}
            running={false}
            awaitingApproval={false}
            started={false}
            hasDocs={false}
            toolCount={toolCount}
            serverCount={connected.length}
            attachments={null}
            modelPicker={<ModelPicker models={models} defaultId={defaultModel} value={model} disabled={false} onChange={onModelChange} />}
            onSend={(text) => void start({ send: text })}
            onStop={() => undefined}
            onFiles={attach}
            onEditLast={() => undefined}
            onOpenIntegrations={onOpenIntegrations}
          />
        </EmptyChat>
      </div>
    </div>
  );
}
