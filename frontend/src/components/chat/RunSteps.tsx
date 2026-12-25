import { ChevronRight, Layers } from "lucide-react";
import { useState } from "react";
import { fmtMs } from "../../lib/format";
import { serverIcon, serverName } from "../../lib/serverMeta";
import { RiskBadge } from "../ui";
import { CopyButton } from "./CopyButton";
import { prettyContent, type Step, type StepStatus } from "./steps";
import { ThreadRow, type BeadKind } from "./Thread";

const STATUS_LABEL: Record<StepStatus, string> = {
  running: "running",
  awaiting: "waiting for approval",
  success: "done",
  error: "failed",
  interrupted: "not finished",
  rejected: "rejected by you",
};

function beadKind(step: Step): BeadKind {
  if (step.status === "success") return step.info && step.info.risk !== "read" ? "changed" : "done";
  if (step.status === "error") return "failed";
  return step.status === "running" ? "running" : step.status === "awaiting" ? "waiting" : "off";
}

/** The tool calls the agent made in a row, as beads on the thread; a long finished run is folded. */
export function StepRows({ steps, live, onInspect }: { steps: Step[]; live: boolean; onInspect?: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const folds = steps.length > 5 && !live;
  const failed = steps.filter((s) => s.status === "error").length;
  return (
    <>
      {folds && (
        <ThreadRow icon={Layers}>
          <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="group flex min-h-[30px] w-full items-center gap-2 text-left text-[13px]">
            <span className="font-semibold text-fg">Used {steps.length} tools</span>
            {failed > 0 && <span className="text-danger">{failed} failed</span>}
            <span className="text-fg-muted group-hover:text-fg">{open ? "Hide steps" : "Show steps"}</span>
            <ChevronRight size={14} className={`text-fg-subtle transition-transform ${open ? "rotate-90" : ""}`} aria-hidden />
          </button>
        </ThreadRow>
      )}
      {(!folds || open) && steps.map((s) => <StepRow key={s.call.id} step={s} onInspect={onInspect} />)}
    </>
  );
}

function StepRow({ step, onInspect }: { step: Step; onInspect?: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const off = step.status === "interrupted" || step.status === "rejected";
  return (
    <ThreadRow icon={serverIcon(step.server)} kind={beadKind(step)} label={STATUS_LABEL[step.status]}>
      <div data-testid="tool-card" data-status={off ? "error" : step.status}>
        <button
          type="button"
          onClick={() => {
            setOpen((o) => !o);
            onInspect?.(step.call.id);
          }}
          aria-expanded={open}
          className="group/row flex min-h-[30px] w-full items-start gap-3 py-[3px] text-left text-[13px] leading-6"
        >
          <span className="line-clamp-2 min-w-0 flex-1 break-words">
            <strong className="font-semibold text-fg">{serverName(step.server)}</strong>{" "}
            <span className={step.status === "running" ? "text-shimmer" : "text-fg-muted"}>
              {step.title}
              {step.summary && `: ${step.summary}`}
            </span>
          </span>
          {step.status !== "success" && step.status !== "running" && (
            <span className={`shrink-0 text-[12.5px] leading-6 ${step.status === "error" ? "text-danger" : "text-fg-muted"}`}>{STATUS_LABEL[step.status]}</span>
          )}
          {step.durationMs != null && !off && step.status !== "awaiting" && (
            <span className="shrink-0 text-[12.5px] leading-6 text-fg-subtle tabular-nums max-sm:hidden">{fmtMs(step.durationMs)}</span>
          )}
          <ChevronRight size={14} className={`mt-[5px] shrink-0 text-fg-subtle transition-transform group-hover/row:text-fg ${open ? "rotate-90" : ""}`} aria-hidden />
        </button>
        {open && (
          <div className="mt-1 animate-fade-in rounded-xl border border-border bg-surface-1 p-3">
            <StepDetail step={step} />
          </div>
        )}
      </div>
    </ThreadRow>
  );
}
/** Arguments and result of one step (inline and in the inspector). */
export function StepDetail({ step }: { step: Step }) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-mono text-[12.5px] text-fg-muted">{step.call.name}</span>
        <RiskBadge risk={step.info?.risk} />
        {step.info?.approval && step.info.approval !== "auto" && (
          <span className="text-[12px] text-fg-subtle">· approval {step.info.approval === "ask" ? "asked first" : step.info.approval}</span>
        )}
      </div>
      <Block label="Arguments" text={JSON.stringify(step.call.args, null, 2)} />
      {step.result ? (
        <Block
          label={step.status === "rejected" ? "Rejected" : step.result.status === "error" ? "Error" : "Result"}
          text={prettyContent(step.result.content).text}
          note={step.result.truncated ? "The result was shortened for the model." : undefined}
          tone={step.status === "error" ? "error" : undefined}
        />
      ) : (
        <p className="text-[12.5px] text-fg-subtle">
          {step.status === "running" ? "Waiting for the result…" : step.status === "awaiting" ? "Waiting for your approval." : "This step didn't finish (stopped or interrupted)."}
        </p>
      )}
    </div>
  );
}

function Block({ label, text, note, tone }: { label: string; text: string; note?: string; tone?: "error" }) {
  const [all, setAll] = useState(false);
  const lines = text.split("\n");
  const long = lines.length > 30;
  const shown = long && !all ? lines.slice(0, 30).join("\n") : text;
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <span className="text-[12px] font-medium text-fg-subtle">{label}</span>
        <CopyButton text={text} label={`Copy ${label.toLowerCase()}`} className="!size-6" />
      </div>
      <pre
        className={`max-h-80 overflow-auto rounded-lg border p-2.5 font-mono text-[12.5px] leading-relaxed break-words whitespace-pre-wrap ${
          tone === "error" ? "border-danger/25 bg-danger-soft text-danger" : "border-border bg-surface-1 text-fg-muted"
        }`}
      >
        {shown}
      </pre>
      {long && (
        <button type="button" className="mt-1 text-[12.5px] font-medium text-accent-fg hover:underline" onClick={() => setAll((a) => !a)}>
          {all ? "Show less" : `Show all ${lines.length} lines`}
        </button>
      )}
      {note && <p className="mt-1 text-[12px] text-fg-subtle">{note}</p>}
    </div>
  );
}
