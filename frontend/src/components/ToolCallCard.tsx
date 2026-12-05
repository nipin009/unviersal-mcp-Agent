import { Check, ChevronRight, CircleAlert, Clock, Wrench } from "lucide-react";
import { useState } from "react";
import type { ToolCall, ToolInfo, ToolMessage } from "../api/types";
import { RiskBadge, Spinner, splitToolName } from "./ui";

type Status = "running" | "awaiting" | "success" | "error";

export function ToolCallCard({
  call,
  result,
  info,
  awaitingApproval,
  live,
}: {
  call: ToolCall;
  result: ToolMessage | undefined;
  info: ToolInfo | undefined;
  awaitingApproval: boolean;
  live: boolean; // part of the run in progress
}) {
  const [open, setOpen] = useState(false);
  const { server, tool } = splitToolName(call.name);
  const status: Status = result
    ? result.status
    : awaitingApproval
      ? "awaiting"
      : live
        ? "running"
        : "error"; // no result and not running: interrupted

  const icon = {
    running: <Spinner className="text-indigo-500" />,
    awaiting: <Clock size={14} className="text-amber-500" />,
    success: <Check size={14} className="text-emerald-600" />,
    error: <CircleAlert size={14} className="text-red-500" />,
  }[status];

  const argPreview = Object.entries(call.args)
    .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(", ");

  return (
    <div
      className="overflow-hidden rounded-lg border border-zinc-200 bg-white text-sm dark:border-zinc-800 dark:bg-zinc-900"
      data-testid="tool-card"
      data-status={status}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/60"
        aria-expanded={open}
      >
        <ChevronRight size={14} className={`shrink-0 text-zinc-400 transition-transform ${open ? "rotate-90" : ""}`} />
        {icon}
        <Wrench size={13} className="shrink-0 text-zinc-400" />
        <span className="shrink-0 font-medium">{info?.title ?? tool}</span>
        {server && <span className="shrink-0 text-xs text-zinc-500">{server}</span>}
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-zinc-500">{argPreview}</span>
        <RiskBadge risk={info?.risk} />
      </button>
      {open && (
        <div className="space-y-2 border-t border-zinc-200 bg-zinc-50/60 px-3 py-2 dark:border-zinc-800 dark:bg-zinc-950/40">
          <Section label="Arguments" text={JSON.stringify(call.args, null, 2)} />
          {result && (
            <Section
              label={result.status === "error" ? "Error" : "Result"}
              text={result.content + (result.truncated ? "\n… (truncated)" : "")}
              tone={result.status === "error" ? "error" : undefined}
            />
          )}
        </div>
      )}
    </div>
  );
}

function Section({ label, text, tone }: { label: string; text: string; tone?: "error" }) {
  return (
    <div>
      <div className="mb-1 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">{label}</div>
      <pre
        className={`max-h-72 overflow-auto rounded-md p-2 font-mono text-xs whitespace-pre-wrap break-words ${
          tone === "error"
            ? "bg-red-50 text-red-800 dark:bg-red-950/50 dark:text-red-300"
            : "bg-white text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300"
        }`}
      >
        {text}
      </pre>
    </div>
  );
}
