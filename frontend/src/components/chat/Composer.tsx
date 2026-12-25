import { ArrowUp, Mic, Plus, Square, X } from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ACCEPT } from "../Attachments";
import { useUsage } from "../../hooks/useUsage";
import { useVoice } from "../../hooks/useVoice";
import { IconButton, Spinner } from "../ui";

export interface ComposerHandle {
  focus: () => void;
  /** Add a line to the message (a picked result card); several picks make several lines. */
  insert: (line: string) => void;
  /** Replace the message with a suggested one, ready to edit or send. */
  fill: (text: string) => void;
  /** What is typed right now. */
  text: () => string;
}

/** The message box: grows with its text; attachments above, controls in its footer. */
export const Composer = forwardRef<
  ComposerHandle,
  {
    running: boolean;
    awaitingApproval: boolean;
    started: boolean;
    hasDocs: boolean;
    toolCount: number;
    serverCount: number;
    attachments: ReactNode;
    modelPicker: ReactNode;
    onSend: (text: string) => void;
    onStop: () => void;
    onFiles: (files: File[]) => void;
    onEditLast: () => void;
    onOpenIntegrations: () => void;
  }
>(function Composer(
  { running, awaitingApproval, started, hasDocs, toolCount, serverCount, attachments, modelPicker, onSend, onStop, onFiles, onEditLast, onOpenIntegrations },
  ref,
) {
  const [text, setText] = useState("");
  const area = useRef<HTMLTextAreaElement>(null);
  const files = useRef<HTMLInputElement>(null);
  const blocked = running || awaitingApproval;
  const usage = useUsage(running);
  const voice = useVoice((heard, send) => {
    const all = text.trim() ? `${text.trim()} ${heard}` : heard;
    if (send && !blocked) {
      setText("");
      onSend(all);
    } else {
      setText(all);
      area.current?.focus();
    }
  });
  const recording = voice.state === "recording";
  useImperativeHandle(
    ref,
    () => ({
      focus: () => area.current?.focus(),
      text: () => area.current?.value ?? "",
      fill: (draft: string) => {
        setText(draft);
        area.current?.focus();
      },
      insert: (line: string) => {
        setText((t) => (t.trim() ? `${t.replace(/\s+$/, "")}\n${line}` : line));
        requestAnimationFrame(() => {
          const el = area.current;
          if (!el) return;
          el.focus();
          el.setSelectionRange(el.value.length, el.value.length);
        });
      },
    }),
    [],
  );

  // Grow with the text, up to 40% of the window; then scroll inside.
  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${Math.min(el.scrollHeight, window.innerHeight * 0.4)}px`;
  }, [text]);

  useEffect(() => {
    if (!blocked) area.current?.focus();
  }, [blocked]);

  function submit() {
    if (recording) return voice.finish("send");
    if (voice.state !== "idle") return;
    const content = text.trim();
    if (!content || blocked) return;
    setText("");
    onSend(content);
  }

  return (
    <>
    <div
      className={`rounded-2xl border bg-surface-1 transition-[border-color,box-shadow] duration-200 ${
        recording ? "border-danger" : awaitingApproval ? "border-border" : "border-border-strong shadow-[var(--shadow-raised)] focus-within:border-fg-subtle"
      }`}>
      {attachments}
      <input
        ref={files}
        type="file"
        accept={ACCEPT}
        multiple
        hidden
        data-testid="file-input"
        onChange={(e) => {
          if (e.target.files?.length) onFiles(Array.from(e.target.files));
          e.target.value = "";
        }}
      />
      <div className="flex items-end gap-1 p-[6px]">
      <IconButton label="Attach files or pictures" className="!size-[30px] !rounded-lg !text-fg" onClick={() => files.current?.click()} disabled={awaitingApproval}>
        <Plus size={17} />
      </IconButton>
      <textarea
        ref={area}
        className="block max-h-[40vh] min-h-[30px] min-w-0 flex-1 resize-none bg-transparent py-[5px] text-[13.5px] leading-[20px] text-fg outline-none placeholder:overflow-hidden placeholder:text-ellipsis placeholder:whitespace-nowrap placeholder:text-fg-muted disabled:cursor-not-allowed"
        rows={1}
        placeholder={
          recording ? "Listening…" : voice.state === "transcribing" ? "Writing down what you said…" : awaitingApproval ? "Answer the question above first" : hasDocs ? "Ask about your files, or anything else" : started ? "Reply" : "Ask Hugo to do something"
        }
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            submit();
          } else if (e.key === "ArrowUp" && !text && !blocked) {
            e.preventDefault();
            onEditLast();
          } else if (e.key === "Escape" && running) {
            e.preventDefault();
            onStop();
          }
        }}
        onPaste={(e) => {
          // A pasted screenshot or copied picture is uploaded like an attachment.
          const pasted = Array.from(e.clipboardData.files);
          if (pasted.length) {
            e.preventDefault();
            onFiles(pasted);
          }
        }}
        disabled={awaitingApproval}
        aria-label="Message"
      />
        {recording && (
          <>
            <span className="flex h-[30px] items-center gap-2 px-1 text-[12.5px] text-fg-muted tabular-nums" role="timer" aria-label="Recording time">
              <span className="size-2 animate-pulse rounded-full bg-danger" />
              {Math.floor(voice.seconds / 60)}:{String(voice.seconds % 60).padStart(2, "0")}
            </span>
            <IconButton label="Cancel recording" shortcut="Esc" className="!size-[30px] !rounded-lg" onClick={() => voice.finish("cancel")}>
              <X size={16} />
            </IconButton>
          </>
        )}
        {voice.enabled && (
          <IconButton
            label={recording ? (blocked ? "Stop and keep the text" : "Stop and send") : voice.state === "transcribing" ? "Writing down what you said" : "Speak your message"}
            variant={recording ? "primary" : "ghost"}
            className={`!size-[30px] !rounded-lg ${recording ? "" : "!text-fg"}`}
            onClick={() => (recording ? voice.finish("send") : voice.state === "idle" ? void voice.start() : undefined)}
            disabled={!recording && (awaitingApproval || voice.state === "transcribing")} // "starting" too would drop the focus
          >
            {recording ? <ArrowUp size={15} /> : voice.state === "idle" ? <Mic size={16} /> : <Spinner size={15} />}
          </IconButton>
        )}
        {running ? (
          <IconButton label="Stop" shortcut="Esc" variant="secondary" className="!size-[30px] !rounded-lg" onClick={onStop}>
            <Square size={13} className="fill-current" />
          </IconButton>
        ) : recording ? null : ( // the microphone is the send button now
          <IconButton label="Send" shortcut="⏎" variant="primary" className="!size-[30px] !rounded-lg" onClick={submit} disabled={blocked || voice.state !== "idle" || !text.trim()}>
            <ArrowUp size={15} />
          </IconButton>
        )}
      </div>
    </div>
    {voice.error && (
      <p role="alert" className="mt-1.5 flex items-center gap-1 px-2 text-[12.5px] text-danger">
        {voice.error}
        <IconButton label="Dismiss" size="sm" onClick={voice.clearError}>
          <X size={13} />
        </IconButton>
      </p>
    )}
    <div className="mt-1 flex min-h-6 items-center gap-1 px-1 text-[12px] text-fg-muted">
      {modelPicker}
      {toolCount > 0 && (
        <button type="button" onClick={onOpenIntegrations} className="h-6 rounded-md px-1.5 transition-colors hover:bg-surface-2 hover:text-fg">
          {toolCount} tools in {serverCount} apps
        </button>
      )}
      {usage && (
        <span className={`ml-auto px-1.5 tabular-nums ${usage.left === 0 ? "text-danger" : ""}`} data-testid="questions-left">
          {usage.left === 0 ? "No questions left today" : `${usage.left} of ${usage.limit} questions left today`}
        </span>
      )}
    </div>
    </>
  );
});
