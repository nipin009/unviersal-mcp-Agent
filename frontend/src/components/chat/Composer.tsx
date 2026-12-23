import { ArrowUp, Plus, Square } from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ACCEPT } from "../Attachments";
import { IconButton } from "../ui";

export interface ComposerHandle {
  focus: () => void;
  /** Add a line to the message (a picked result card); several picks make several lines. */
  insert: (line: string) => void;
  /** Replace the message with a suggested one, ready to edit or send. */
  fill: (text: string) => void;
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
  useImperativeHandle(
    ref,
    () => ({
      focus: () => area.current?.focus(),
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
    const content = text.trim();
    if (!content || blocked) return;
    setText("");
    onSend(content);
  }

  return (
    <>
    <div
      className={`rounded-[18px] border-[1.5px] bg-surface-1 transition-colors duration-200 ${
        awaitingApproval ? "border-border" : "border-border-strong focus-within:border-accent"
      }`}
    >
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
      <div className="flex items-end gap-1 p-[7px]">
      <IconButton label="Attach files or pictures" className="!size-[46px] !rounded-xl !text-fg" onClick={() => files.current?.click()} disabled={awaitingApproval}>
        <Plus size={22} strokeWidth={1.8} />
      </IconButton>
      <textarea
        ref={area}
        className="block max-h-[40vh] min-h-[46px] min-w-0 flex-1 resize-none bg-transparent py-[10px] text-[16px] leading-[26px] text-fg outline-none placeholder:overflow-hidden placeholder:text-ellipsis placeholder:whitespace-nowrap placeholder:text-fg-muted disabled:cursor-not-allowed"
        rows={1}
        placeholder={
          awaitingApproval ? "Answer the question above first" : hasDocs ? "Ask about your files, or anything else" : started ? "Reply" : "Ask Nexus to do something"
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
        {running ? (
          <IconButton label="Stop" shortcut="Esc" variant="secondary" className="!size-[46px] !rounded-xl" onClick={onStop}>
            <Square size={14} className="fill-current" />
          </IconButton>
        ) : (
          <IconButton label="Send" shortcut="⏎" variant="primary" className="!size-[46px] !rounded-xl" onClick={submit} disabled={blocked || !text.trim()}>
            <ArrowUp size={21} strokeWidth={2.2} />
          </IconButton>
        )}
      </div>
    </div>
    <div className="mt-1.5 flex min-h-8 items-center gap-1 px-1 text-[14px] text-fg-muted">
      {modelPicker}
      {toolCount > 0 && (
        <button type="button" onClick={onOpenIntegrations} className="h-8 rounded-[10px] px-2 transition-colors hover:bg-surface-2 hover:text-fg">
          {toolCount} tools in {serverCount} apps
        </button>
      )}
    </div>
    </>
  );
});
