import { ArrowUp, Paperclip, Square, Wrench } from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ACCEPT } from "../Attachments";
import { IconButton, Kbd, Tooltip } from "../ui";

export interface ComposerHandle {
  focus: () => void;
  /** Add a line to the message (a picked result card); several picks make several lines. */
  insert: (line: string) => void;
}

/** The message box: grows with its text; attachments above, controls in its footer. */
export const Composer = forwardRef<
  ComposerHandle,
  {
    running: boolean;
    awaitingApproval: boolean;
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
  { running, awaitingApproval, hasDocs, toolCount, serverCount, attachments, modelPicker, onSend, onStop, onFiles, onEditLast, onOpenIntegrations },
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
    <div
      className={`rounded-[20px] border bg-surface-1 shadow-[var(--shadow-raised)] transition-[border-color,box-shadow] duration-200 ${
        awaitingApproval ? "border-border opacity-80" : "border-border-strong focus-within:border-accent/50 focus-within:shadow-[0_0_0_4px_var(--c-accent-soft),var(--shadow-raised)]"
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
      <textarea
        ref={area}
        className="block max-h-[40vh] min-h-[52px] w-full resize-none bg-transparent px-4 pt-3.5 pb-1 text-[15px] leading-relaxed text-fg outline-none placeholder:text-fg-subtle placeholder:overflow-hidden placeholder:text-ellipsis placeholder:whitespace-nowrap disabled:cursor-not-allowed"
        rows={1}
        placeholder={
          awaitingApproval ? "Answer the approval request above first" : hasDocs ? "Ask about your files and pictures, or anything else…" : "Ask Nexus to do something…"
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
      <div className="flex items-center gap-1 px-2 pt-1 pb-2">
        <IconButton label="Attach files or pictures" onClick={() => files.current?.click()} disabled={awaitingApproval}>
          <Paperclip size={16} />
        </IconButton>
        {modelPicker}
        {toolCount > 0 && (
          <Tooltip content="Integrations and their tools">
            <button
              type="button"
              onClick={onOpenIntegrations}
              className="hidden h-8 items-center gap-1.5 rounded-lg px-2 text-[12.5px] text-fg-subtle transition-colors hover:bg-surface-2 hover:text-fg sm:flex"
            >
              <Wrench size={13} aria-hidden />
              {toolCount} tools · {serverCount} servers
            </button>
          </Tooltip>
        )}
        <div className="flex-1" />
        {running ? (
          <IconButton label="Stop" shortcut="Esc" variant="secondary" className="!rounded-full" onClick={onStop}>
            <Square size={12} className="fill-current" />
          </IconButton>
        ) : (
          <IconButton label="Send" shortcut="⏎" variant="primary" className="!rounded-full" onClick={submit} disabled={blocked || !text.trim()}>
            <ArrowUp size={17} strokeWidth={2.4} />
          </IconButton>
        )}
      </div>
    </div>
  );
});

export function ComposerHint() {
  return (
    <p className="hidden items-center justify-center gap-1.5 pt-2 text-center text-[11.5px] text-fg-subtle sm:flex">
      <Kbd>⏎</Kbd> send <span className="opacity-50">·</span> <Kbd>⇧⏎</Kbd> new line <span className="opacity-50">·</span> Actions that change
      things ask you first
    </p>
  );
}
