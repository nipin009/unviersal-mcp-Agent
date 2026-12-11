import { Ban, Check, ChevronRight, CircleAlert, Clock, Download, Layers } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { fmtMs } from "../../lib/format";
import { serverName } from "../../lib/serverMeta";
import { RiskBadge, ServerTile, Spinner } from "../ui";
import { CopyButton } from "./CopyButton";
import { prettyContent, type Step, type StepStatus } from "./steps";

/** The tool calls the agent made in a row, as one block of steps (Cursor-style). */
export function StepGroup({ steps, live, onInspect }: { steps: Step[]; live: boolean; onInspect?: (id: string) => void }) {
  const anyOpenWorthy = steps.some((s) => s.status === "running" || s.status === "awaiting" || s.status === "error");
  const [open, setOpen] = useState(steps.length <= 3 || live || anyOpenWorthy);
  useEffect(() => {
    if (live || anyOpenWorthy) setOpen(true);
  }, [live, anyOpenWorthy]);

  const done = steps.filter((s) => s.status === "success" || s.status === "error").length;
  const errors = steps.filter((s) => s.status === "error").length;
  // Calls run in parallel: show wall-clock time when start times are known, else the sum.
  const timed = steps.filter((s) => s.timing && s.durationMs != null);
  const total =
    timed.length === steps.length && timed.length
      ? Math.max(...timed.map((s) => s.timing!.start + s.durationMs!)) - Math.min(...timed.map((s) => s.timing!.start))
      : steps.reduce((a, s) => a + (s.durationMs ?? 0), 0);
  const running = steps.some((s) => s.status === "running");
  const servers = [...new Set(steps.map((s) => s.server).filter(Boolean))];

  return (
    <div className="animate-rise-in overflow-hidden rounded-xl border border-border bg-surface-1" data-testid="step-group">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex h-9 w-full items-center gap-2 px-3 text-left text-[12.5px] text-fg-muted transition-colors hover:bg-surface-2/60"
      >
        {running ? <Spinner className="text-accent-fg" size={13} /> : <Layers size={13} className="text-fg-subtle" />}
        <span className={running ? "text-shimmer font-medium" : "font-medium text-fg"}>
          {running ? "Working" : steps.length === 1 ? "Used 1 tool" : `Used ${steps.length} tools`}
        </span>
        {running && steps.length > 1 && (
          <span className="text-fg-subtle">
            {done} of {steps.length}
          </span>
        )}
        <span className="flex -space-x-1">
          {servers.slice(0, 5).map((s) => (
            <ServerTile key={s} name={s} size="xs" className="ring-2 !ring-surface-1" />
          ))}
        </span>
        {errors > 0 && <span className="text-danger">· {errors} failed</span>}
        <span className="flex-1" />
        {total > 0 && !running && <span className="font-mono text-[11px] text-fg-subtle tabular-nums">{fmtMs(total)}</span>}
        <ChevronRight size={14} className={`shrink-0 text-fg-subtle transition-transform duration-200 ${open ? "rotate-90" : ""}`} />
      </button>
      {open && (
        <div className="border-t border-border">
          {steps.map((s, i) => (
            <StepRow key={s.call.id} step={s} last={i === steps.length - 1} onInspect={onInspect} />
          ))}
        </div>
      )}
    </div>
  );
}

const STATUS_ICON: Record<StepStatus, React.ReactNode> = {
  running: <Spinner className="text-accent-fg" size={13} />,
  awaiting: <Clock size={13} className="text-warn" />,
  success: <Check size={13} className="text-ok" strokeWidth={2.5} />,
  error: <CircleAlert size={13} className="text-danger" />,
  interrupted: <Ban size={13} className="text-fg-subtle" />,
  rejected: <Ban size={13} className="text-warn" />,
};

const STATUS_LABEL: Record<StepStatus, string> = {
  running: "running",
  awaiting: "waiting for approval",
  success: "done",
  error: "failed",
  interrupted: "not finished",
  rejected: "rejected by you",
};

export function StepRow({ step, last, onInspect }: { step: Step; last: boolean; onInspect?: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className={last ? "" : "border-b border-border"} data-testid="tool-card" data-status={step.status === "interrupted" || step.status === "rejected" ? "error" : step.status}>
      <button
        type="button"
        onClick={() => {
          setOpen((o) => !o);
          onInspect?.(step.call.id);
        }}
        aria-expanded={open}
        className="group/row flex min-h-9 w-full items-center gap-2.5 px-3 py-1.5 text-left transition-colors hover:bg-surface-2/60"
      >
        <span className="flex w-4 shrink-0 justify-center" title={STATUS_LABEL[step.status]} aria-label={STATUS_LABEL[step.status]}>
          {STATUS_ICON[step.status]}
        </span>
        <ServerTile name={step.server} size="sm" />
        <span className="shrink-0 text-[13px] font-medium text-fg">{step.title}</span>
        <span className="hidden shrink-0 text-[12px] text-fg-subtle sm:inline">{serverName(step.server)}</span>
        <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-fg-subtle">{step.summary}</span>
        {step.status === "error" && <span className="shrink-0 text-[11.5px] text-danger">failed</span>}
        {step.status === "interrupted" && <span className="shrink-0 text-[11.5px] text-fg-subtle">not finished</span>}
        {step.status === "rejected" && <span className="shrink-0 text-[11.5px] text-warn">rejected</span>}
        {step.durationMs != null && (step.status === "success" || step.status === "error" || step.status === "running") && (
          <span className="shrink-0 font-mono text-[11px] text-fg-subtle tabular-nums">{fmtMs(step.durationMs)}</span>
        )}
        <ChevronRight size={13} className={`shrink-0 text-fg-subtle opacity-0 transition-[transform,opacity] group-hover/row:opacity-100 ${open ? "rotate-90 opacity-100" : ""}`} />
      </button>
      {step.server === "reports" && step.result?.status === "success" && <ReportPreview content={step.result.content} />}
      {open && (
        <div className="animate-fade-in border-t border-border bg-surface-2/40 px-3 py-3">
          <StepDetail step={step} />
        </div>
      )}
    </div>
  );
}

/** Arguments and result of one step (inline and in the inspector). */
export function StepDetail({ step }: { step: Step }) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-mono text-[11.5px] text-fg-muted">{step.call.name}</span>
        <RiskBadge risk={step.info?.risk} />
        {step.info?.approval && step.info.approval !== "auto" && (
          <span className="text-[11px] text-fg-subtle">· approval {step.info.approval === "ask" ? "asked first" : step.info.approval}</span>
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
        <p className="text-[12px] text-fg-subtle">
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
        <span className="text-[11px] font-medium text-fg-subtle">{label}</span>
        <CopyButton text={text} label={`Copy ${label.toLowerCase()}`} className="!size-6" />
      </div>
      <pre
        className={`max-h-80 overflow-auto rounded-lg border p-2.5 font-mono text-[11.5px] leading-relaxed break-words whitespace-pre-wrap ${
          tone === "error" ? "border-danger/25 bg-danger-soft text-danger" : "border-border bg-surface-1 text-fg-muted"
        }`}
      >
        {shown}
      </pre>
      {long && (
        <button type="button" className="mt-1 text-[11.5px] font-medium text-accent-fg hover:underline" onClick={() => setAll((a) => !a)}>
          {all ? "Show less" : `Show all ${lines.length} lines`}
        </button>
      )}
      {note && <p className="mt-1 text-[11px] text-fg-subtle">{note}</p>}
    </div>
  );
}

/** The file a reports tool made: a chart is shown, other files get a download button. */
function ReportPreview({ content }: { content: string }) {
  let path: string | undefined;
  try {
    const parsed: unknown = JSON.parse(content);
    if (parsed && typeof parsed === "object" && typeof (parsed as { path?: unknown }).path === "string") path = (parsed as { path: string }).path;
  } catch {
    /* not JSON: nothing to show */
  }
  const isImage = path?.toLowerCase().endsWith(".png") ?? false;
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!path || !isImage) return;
    let revoked = false;
    let objectUrl: string | undefined;
    api
      .reportFile(path)
      .then((u) => {
        if (revoked) URL.revokeObjectURL(u);
        else setUrl((objectUrl = u));
      })
      .catch(() => setFailed(true));
    return () => {
      revoked = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path, isImage]);

  if (!path) return null;
  const name = path.split("/").pop() ?? path;
  const ext = name.includes(".") ? name.slice(name.lastIndexOf(".") + 1).toUpperCase() : "FILE";
  const download = async () => {
    try {
      const u = await api.reportFile(path);
      const a = document.createElement("a");
      a.href = u;
      a.download = name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(u), 10_000);
    } catch {
      setFailed(true);
    }
  };

  return (
    <div className="space-y-2 border-t border-border px-3 py-3" data-testid="report-preview">
      {isImage && url && <img src={url} alt={name} className="max-h-[28rem] animate-fade-in rounded-lg border border-border bg-white" />}
      {isImage && !url && !failed && <div className="skeleton h-56 w-full max-w-lg" />}
      <button
        type="button"
        onClick={download}
        className="flex items-center gap-2.5 rounded-lg border border-border bg-surface-2 py-1.5 pr-3 pl-1.5 text-left transition-colors hover:border-border-strong"
      >
        <span className="flex size-8 items-center justify-center rounded-md bg-accent-soft font-mono text-[9.5px] font-semibold text-accent-fg">{ext}</span>
        <span>
          <span className="block text-[12.5px] font-medium text-fg">{name}</span>
          <span className="block text-[11px] text-fg-subtle">Download</span>
        </span>
        <Download size={14} className="ml-2 text-fg-subtle" />
      </button>
      {failed && <span className="ml-2 text-[11.5px] text-danger">file not available</span>}
    </div>
  );
}
