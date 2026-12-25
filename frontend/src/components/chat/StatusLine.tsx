import type { Phase } from "../../hooks/useThread";
import { splitToolName } from "../../lib/format";
import { serverName } from "../../lib/serverMeta";
import type { ToolInfo } from "../../api/types";
import { ServerTile } from "../ui";

const STAGE_LABEL = {
  preparing: "Getting ready…", // recalling memories and documents, choosing tools
  thinking: "Thinking…",
  checking: "Checking the answer…",
  compacting: "Summarizing earlier messages…",
} as const;

/** One line about what the agent is doing, from run events only (no reasoning is shown). */
export function StatusLine({ phase, tools }: { phase: Phase; tools: Map<string, ToolInfo> }) {
  let content: React.ReactNode = null;
  if (phase.kind === "thinking") content = <span className="text-shimmer font-medium">{STAGE_LABEL[phase.stage]}</span>;
  else if (phase.kind === "tools") {
    const first = phase.calls[0]!;
    const { server, tool } = splitToolName(first.name);
    const title = tools.get(first.name)?.title ?? tool;
    content = (
      <>
        <ServerTile name={first.server ?? server} size="sm" />
        <span className="text-shimmer font-medium">
          Using {title} <span className="font-normal">· {serverName(first.server ?? server)}</span>
        </span>
        {phase.calls.length > 1 && <span className="text-fg-subtle">and {phase.calls.length - 1} more</span>}
      </>
    );
  }
  if (!content) return null;
  return (
    <div className="flex h-[30px] animate-fade-in items-center gap-2 text-[13.5px]" data-testid="run-status" role="status" aria-live="polite">
      {content}
    </div>
  );
}
