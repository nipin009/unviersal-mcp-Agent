import { FileText, PanelRightClose, Wrench } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import type { ApprovalRequest, DocumentInfo, Message, ToolInfo, ToolMessage } from "../../api/types";
import type { StepTiming } from "../../hooks/useThread";
import { fmtMs } from "../../lib/format";
import { EmptyState, IconButton, ServerTile } from "../ui";
import { StepDetail } from "./RunSteps";
import { buildStep, type Step } from "./steps";

interface TurnSteps {
  key: string;
  question: string;
  steps: Step[];
}

/** The agent's work in this conversation: steps per turn with timing, details of one step,
 * and the files attached. Everything comes from the messages already loaded. */
export function Inspector({
  messages,
  timings,
  tools,
  pending,
  running,
  docs,
  selected,
  now,
  onSelect,
  onClose,
}: {
  messages: Message[];
  timings: Record<string, StepTiming>;
  tools: Map<string, ToolInfo>;
  pending: ApprovalRequest | null;
  running: boolean;
  docs: DocumentInfo[];
  selected: string | null;
  now: number;
  onSelect: (id: string | null) => void;
  onClose: () => void;
}) {
  const turns = useMemo(() => {
    const results = new Map<string, ToolMessage>();
    for (const m of messages) if (m.role === "tool") results.set(m.tool_call_id, m);
    const awaiting = new Set(pending?.requests.map((r) => r.tool_call_id) ?? []);
    const lastUser = messages.map((m) => m.role).lastIndexOf("user");
    const out: TurnSteps[] = [];
    let current: TurnSteps | null = null;
    messages.forEach((m, i) => {
      if (m.role === "user") {
        current = { key: `u${i}`, question: m.content, steps: [] };
        out.push(current);
      } else if (m.role === "assistant" && m.tool_calls.length) {
        if (!current) {
          current = { key: `u${i}`, question: "", steps: [] };
          out.push(current);
        }
        const live = running && i > lastUser;
        for (const c of m.tool_calls) current.steps.push(buildStep(c, results.get(c.id), tools.get(c.name), timings[c.id], awaiting.has(c.id), live, now));
      }
    });
    return out.filter((t) => t.steps.length).reverse();
  }, [messages, timings, tools, pending, running, now]);

  const all = turns.flatMap((t) => t.steps);
  const step = all.find((s) => s.call.id === selected) ?? null;
  const errors = all.filter((s) => s.status === "error").length;
  const detail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (step) detail.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [step]);

  return (
    <aside className="flex h-full w-full flex-col bg-surface-1" aria-label="Run inspector" data-testid="inspector">
      <div className="flex h-14 shrink-0 items-center gap-2 border-b border-border px-4">
        <span className="flex-1 text-[13.5px] font-medium text-fg">Inspector</span>
        <IconButton label="Close inspector" shortcut="⌘." size="sm" onClick={onClose}>
          <PanelRightClose size={15} />
        </IconButton>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="grid grid-cols-3 gap-px border-b border-border bg-border">
          <Stat label="Tool calls" value={String(all.length)} />
          <Stat label="Failed" value={String(errors)} tone={errors ? "danger" : undefined} />
          <Stat label="Files" value={String(docs.length)} />
        </div>

        {turns.length === 0 ? (
          <EmptyState icon={<Wrench size={18} />} title="No tools used yet">
            When Nexus calls a tool, each step shows up here with its arguments, result and timing.
          </EmptyState>
        ) : (
          <div className="space-y-5 p-4">
            {turns.map((t, ti) => (
              <TurnTimeline key={t.key} turn={t} latest={ti === 0} selected={selected} onSelect={onSelect} />
            ))}
          </div>
        )}

        {step && (
          <div ref={detail} className="border-t border-border p-4">
            <div className="mb-2 flex items-center gap-2">
              <ServerTile name={step.server} size="sm" />
              <span className="text-[13px] font-medium text-fg">{step.title}</span>
              {step.durationMs != null && <span className="font-mono text-[11px] text-fg-subtle">{fmtMs(step.durationMs)}</span>}
            </div>
            <StepDetail step={step} />
          </div>
        )}

        {docs.length > 0 && (
          <div className="border-t border-border p-4">
            <h3 className="mb-2 text-[11.5px] font-medium text-fg-subtle">Files in this conversation</h3>
            <ul className="space-y-1">
              {docs.map((d) => (
                <li key={d.id} className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[12.5px] hover:bg-surface-2">
                  <FileText size={14} className="shrink-0 text-fg-subtle" />
                  <span className="min-w-0 flex-1 truncate text-fg">{d.filename}</span>
                  <span className={`text-[11px] ${d.status === "error" ? "text-danger" : "text-fg-subtle"}`}>
                    {d.status === "ready" ? `${d.pages} ${d.unit}${d.pages === 1 ? "" : "s"}` : d.status}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </aside>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: "danger" }) {
  return (
    <div className="bg-surface-1 px-4 py-3">
      <div className={`text-[17px] font-semibold tabular-nums ${tone === "danger" ? "text-danger" : "text-fg"}`}>{value}</div>
      <div className="text-[11px] text-fg-subtle">{label}</div>
    </div>
  );
}

const BAR: Record<Step["status"], string> = {
  running: "bg-accent animate-pulse",
  awaiting: "bg-warn",
  success: "bg-ok/80",
  error: "bg-danger",
  interrupted: "bg-fg-subtle",
  rejected: "bg-warn",
};

function TurnTimeline({ turn, latest, selected, onSelect }: { turn: TurnSteps; latest: boolean; selected: string | null; onSelect: (id: string | null) => void }) {
  // Bars need start times for every step: live runs in this tab have them.
  const timed = turn.steps.every((s) => s.timing);
  const start = timed ? Math.min(...turn.steps.map((s) => s.timing!.start)) : 0;
  const end = timed ? Math.max(...turn.steps.map((s) => s.timing!.start + (s.durationMs ?? 0))) : 0;
  const span = Math.max(1, end - start);
  return (
    <section>
      <div className="mb-2 flex items-baseline gap-2">
        <span className="text-[11.5px] font-medium text-fg-subtle">{latest ? "Latest turn" : "Earlier"}</span>
        {timed && <span className="font-mono text-[11px] text-fg-subtle">{fmtMs(end - start)}</span>}
      </div>
      {turn.question && <p className="mb-2 line-clamp-2 text-[12.5px] text-fg-muted">“{turn.question}”</p>}
      <ol className="space-y-0.5">
        {turn.steps.map((s) => (
          <li key={s.call.id}>
            <button
              type="button"
              onClick={() => onSelect(selected === s.call.id ? null : s.call.id)}
              aria-pressed={selected === s.call.id}
              className={`w-full rounded-lg px-2 py-1.5 text-left transition-colors ${selected === s.call.id ? "bg-accent-soft" : "hover:bg-surface-2"}`}
            >
              <div className="flex items-center gap-2">
                <ServerTile name={s.server} size="xs" />
                <span className="min-w-0 flex-1 truncate text-[12.5px] text-fg">{s.title}</span>
                <span className="font-mono text-[10.5px] text-fg-subtle tabular-nums">{s.durationMs != null ? fmtMs(s.durationMs) : s.status === "awaiting" ? "waiting" : ""}</span>
              </div>
              {timed && (
                <div className="relative mt-1.5 h-1 rounded-full bg-surface-3">
                  <div
                    className={`absolute top-0 h-1 rounded-full ${BAR[s.status]}`}
                    style={{ left: `${((s.timing!.start - start) / span) * 100}%`, width: `${Math.max(1.5, ((s.durationMs ?? 0) / span) * 100)}%` }}
                  />
                </div>
              )}
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}
