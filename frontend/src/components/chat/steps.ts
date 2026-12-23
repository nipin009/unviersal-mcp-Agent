import type { ToolCall, ToolInfo, ToolMessage } from "../../api/types";
import type { StepTiming } from "../../hooks/useThread";
import { splitToolName } from "../../lib/format";

export type StepStatus = "running" | "awaiting" | "success" | "error" | "rejected" | "interrupted";

export interface Step {
  call: ToolCall;
  result: ToolMessage | undefined;
  info: ToolInfo | undefined;
  status: StepStatus;
  server: string;
  title: string;
  summary: string;
  durationMs: number | null;
  timing: StepTiming | undefined;
}

const SUMMARY_KEYS = ["query", "q", "url", "path", "location", "title", "expression", "sql", "prompt", "name", "repo", "from_timezone", "to"];

/** The most telling argument of a call, for a one-line preview. */
export function argSummary(args: Record<string, unknown>): string {
  for (const k of SUMMARY_KEYS) {
    const v = args[k];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  const first = Object.values(args).find((v) => typeof v === "string" && v.trim()) as string | undefined;
  if (first) return first.trim();
  const json = JSON.stringify(args);
  return json === "{}" ? "" : json;
}

/** "documents search" next to the name Documents reads as "search". */
function shortTitle(title: string, server: string): string {
  const prefix = `${server.replace(/[-_]+/g, " ")} `.toLowerCase();
  return title.toLowerCase().startsWith(prefix) ? title.slice(prefix.length) : title;
}

export function buildStep(
  call: ToolCall,
  result: ToolMessage | undefined,
  info: ToolInfo | undefined,
  timing: StepTiming | undefined,
  awaiting: boolean,
  live: boolean,
  now: number,
): Step {
  const { server, tool } = splitToolName(call.name);
  // The graph answers a rejected call with this text (graph.py, approvals).
  const rejected = result?.status === "error" && result.content.startsWith("The user rejected this action");
  const status: StepStatus = rejected ? "rejected" : result ? result.status : awaiting ? "awaiting" : live ? "running" : "interrupted";
  const durationMs = timing ? (timing.end ?? (status === "running" ? now : timing.start)) - timing.start : null;
  return {
    call,
    result,
    info,
    status,
    server: server || info?.server || "",
    title: shortTitle(info?.title ?? tool, server || info?.server || ""),
    summary: argSummary(call.args),
    durationMs: durationMs != null && durationMs >= 0 ? durationMs : null,
    timing,
  };
}

/** Tool output as readable text: JSON is pretty-printed. */
export function prettyContent(content: string): { text: string; json: boolean } {
  const t = content.trim();
  if ((t.startsWith("{") || t.startsWith("[")) && t.length < 200_000) {
    try {
      return { text: JSON.stringify(JSON.parse(t), null, 2), json: true };
    } catch {
      /* not JSON */
    }
  }
  return { text: content, json: false };
}
