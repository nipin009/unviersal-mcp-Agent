import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { ApprovalDecision, ApprovalRequest, AuditEntry, Message, RunEvent, RunPhase } from "../api/types";

/** When a tool call started and finished (ms since epoch): live in this tab, or from the audit log. */
export interface StepTiming {
  start: number;
  end?: number;
}

/** What the agent is doing right now, from the run's events (never its reasoning). */
export type Phase =
  | { kind: "idle" }
  | { kind: "thinking"; stage: "preparing" | "thinking" | "checking" | "compacting" }
  | { kind: "tools"; calls: { id: string; name: string; server: string | null }[] }
  | { kind: "writing" }
  | { kind: "approval" };

export interface ThreadView {
  messages: Message[];
  timings: Record<string, StepTiming>;
  activeCalls: { id: string; name: string; server: string | null }[];
  runStartedAt: number | null;
  serverPhase: RunPhase | null; // the latest phase event of the live run
  draft: string; // assistant text streaming in right now
  pending: ApprovalRequest | null;
  running: boolean;
  error: string | null;
  limited: boolean; // the error is "no questions left today", not a failure
  unsent: string | null; // a message the server refused, to put back in the box
  loading: boolean;
  ownData: boolean; // a tool has read the user's own data here
}

const EMPTY: ThreadView = {
  messages: [],
  timings: {},
  activeCalls: [],
  runStartedAt: null,
  serverPhase: null,
  draft: "",
  pending: null,
  running: false,
  error: null,
  limited: false,
  unsent: null,
  loading: true,
  ownData: false,
};

/**
 * Chat state for one thread. Streamed events are applied optimistically; when a run ends
 * the thread is reloaded from the server, which is the source of truth.
 */
export function useThread(threadId: string | null, onRunFinished?: () => void) {
  const [view, setView] = useState<ThreadView>(EMPTY);
  const abortRef = useRef<AbortController | null>(null);
  const idRef = useRef(threadId);
  idRef.current = threadId;

  const loads = useRef(0);
  const load = useCallback(async (id: string) => {
    const n = ++loads.current;
    try {
      // Durations of earlier tool calls come from the audit log; it's optional.
      const [t, audit] = await Promise.all([api.thread(id), api.threadAudit(id).catch(() => [] as AuditEntry[])]);
      if (idRef.current !== id || loads.current !== n) return;
      // An answer from before a message was sent doesn't know that message: once the thread is
      // shown, a live run's own events are newer, and the thread is loaded again when it ends.
      const live = abortRef.current !== null;
      setView((v) =>
        live && !v.loading
          ? v
          : {
              ...v,
              timings: { ...auditTimings(audit), ...v.timings }, // this tab's live timings win
              messages: t.messages,
              pending: t.pending_approval,
              running: t.running,
              ownData: t.own_data,
              draft: t.running ? v.draft : "",
              loading: false,
            },
      );
    } catch (e) {
      if (idRef.current === id && loads.current === n) setView((v) => ({ ...v, error: String(e), loading: false }));
    }
  }, []);

  useEffect(() => {
    abortRef.current?.abort();
    setView(EMPTY);
    if (threadId) void load(threadId);
  }, [threadId, load]);

  // A run that started elsewhere (other tab, closed browser) is polled until it ends.
  useEffect(() => {
    if (!threadId || !view.running || abortRef.current) return;
    const timer = setInterval(() => void load(threadId), 2000);
    return () => clearInterval(timer);
  }, [threadId, view.running, load]);

  // Tokens can arrive hundreds per second: collect them and render once per frame.
  const pendingText = useRef("");
  const frame = useRef<number | null>(null);
  const flush = useCallback(() => {
    frame.current = null;
    const text = pendingText.current;
    pendingText.current = "";
    if (text) setView((v) => ({ ...v, draft: v.draft + text }));
  }, []);

  const apply = useCallback((e: RunEvent) => {
    if (e.type === "token") {
      pendingText.current += e.text;
      frame.current ??= requestAnimationFrame(flush);
      return;
    }
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current);
      flush();
    }
    setView((v) => {
      switch (e.type) {
        case "message":
          return { ...v, messages: [...v.messages, e.message], draft: "" };
        case "message_removed":
          return { ...v, messages: v.messages.filter((m) => m.id !== e.id), draft: "" };
        case "run_started":
          return { ...v, runStartedAt: Date.now() };
        case "phase":
          return { ...v, serverPhase: e.phase };
        case "tool_call":
          return {
            ...v,
            timings: { ...v.timings, [e.id]: { start: Date.now() } },
            activeCalls: [...v.activeCalls.filter((c) => c.id !== e.id), { id: e.id, name: e.name, server: e.server }],
          };
        case "tool_result":
          return {
            ...v,
            ownData: v.ownData || e.own_data === true,
            timings: { ...v.timings, [e.tool_call_id]: { start: v.timings[e.tool_call_id]?.start ?? Date.now(), end: Date.now() } },
            activeCalls: v.activeCalls.filter((c) => c.id !== e.tool_call_id),
            messages: [
              ...v.messages,
              {
                id: null,
                role: "tool",
                tool_call_id: e.tool_call_id,
                name: e.name,
                status: e.status,
                content: e.content,
                truncated: e.truncated,
                images: e.images,
                payment: e.payment,
                cards: e.cards,
                map: e.map,
              },
            ],
          };
        case "approval_required": {
          // Waiting for the user is not tool time: those calls start when approved.
          const ids = new Set(e.requests.map((r) => r.tool_call_id));
          const timings = Object.fromEntries(Object.entries(v.timings).filter(([id]) => !ids.has(id)));
          return { ...v, timings, activeCalls: v.activeCalls.filter((c) => !ids.has(c.id)), pending: { type: "approval_request", requests: e.requests } };
        }
        case "error":
          return { ...v, error: e.message };
        case "done":
          return { ...v, running: false, activeCalls: [], serverPhase: null };
        default:
          return v;
      }
    });
  }, [flush]);

  const run = useCallback(
    async (start: (signal: AbortSignal) => Promise<void>, text: string | null = null) => {
      const id = idRef.current;
      if (!id) return;
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      try {
        await start(ctrl.signal);
      } catch (e) {
        if (!ctrl.signal.aborted)
          setView((v) => ({
            ...v,
            error: e instanceof Error ? e.message : String(e),
            limited: e instanceof ApiError && e.status === 429,
            unsent: e instanceof ApiError ? text : null,
          }));
      } finally {
        if (abortRef.current === ctrl) abortRef.current = null;
        if (!ctrl.signal.aborted) {
          await load(id);
          onRunFinished?.();
        }
      }
    },
    [load, onRunFinished],
  );

  const send = useCallback(
    (text: string) => {
      const id = idRef.current;
      if (!id) return;
      setView((v) => ({
        ...v,
        messages: [...v.messages, { id: null, role: "user", content: text }],
        running: true,
        error: null,
        limited: false,
        unsent: null,
        draft: "",
        activeCalls: [],
        serverPhase: null,
        runStartedAt: Date.now(),
      }));
      return run((signal) => api.sendMessage(id, text, apply, signal), text);
    },
    [run, apply],
  );

  // Replace the last exchange: the same message again (null) or an edited one.
  const retry = useCallback(
    (content: string | null) => {
      const id = idRef.current;
      if (!id) return;
      setView((v) => {
        const last = v.messages.map((m) => m.role).lastIndexOf("user");
        if (last < 0) return v;
        const text = content ?? String(v.messages[last]!.content);
        return {
          ...v,
          messages: [...v.messages.slice(0, last), { id: null, role: "user", content: text }],
          pending: null,
          running: true,
          error: null,
          limited: false,
          unsent: null,
          draft: "",
          activeCalls: [],
          serverPhase: null,
          runStartedAt: Date.now(),
        };
      });
      return run((signal) => api.retry(id, content, apply, signal), content);
    },
    [run, apply],
  );

  const answer = useCallback(
    (decisions: Record<string, ApprovalDecision>) => {
      const id = idRef.current;
      if (!id) return;
      setView((v) => {
        const now = Date.now();
        const approved = (v.pending?.requests ?? []).filter((r) => decisions[r.tool_call_id]?.decision !== "reject");
        return {
          ...v,
          pending: null,
          running: true,
          error: null,
          limited: false,
          unsent: null,
          serverPhase: null,
          timings: { ...v.timings, ...Object.fromEntries(approved.map((r) => [r.tool_call_id, { start: now }])) },
          activeCalls: approved.map((r) => ({ id: r.tool_call_id, name: r.tool, server: r.server })),
        };
      });
      return run((signal) => api.answerApprovals(id, decisions, apply, signal));
    },
    [run, apply],
  );

  // The run ends on the server; its stream closes with status "cancelled" and the reload
  // shows the stopped answer. A run that already ended answers 409: just reload.
  const stop = useCallback(async () => {
    const id = idRef.current;
    if (!id) return;
    try {
      await api.stopRun(id);
    } catch {
      await load(id);
    }
  }, [load]);

  // Leaving the view stops listening; the run itself continues on the server.
  useEffect(() => () => abortRef.current?.abort(), []);

  const phase: Phase = view.pending
    ? { kind: "approval" }
    : !view.running
      ? { kind: "idle" }
      : view.draft
        ? { kind: "writing" }
        : view.activeCalls.length
          ? { kind: "tools", calls: view.activeCalls }
          : { kind: "thinking", stage: thinkingStage(view.serverPhase) };

  const dismissError = useCallback(() => setView((v) => ({ ...v, error: null })), []);

  return { view, phase, send, answer, stop, retry, dismissError, reload: () => threadId && load(threadId) };
}

function thinkingStage(p: RunPhase | null): "preparing" | "thinking" | "checking" | "compacting" {
  return p === "preparing" || p === "checking" || p === "compacting" ? p : "thinking";
}

/** Timings of finished tool calls from the audit log (it records when each one ended). */
export function auditTimings(audit: AuditEntry[]): Record<string, StepTiming> {
  const out: Record<string, StepTiming> = {};
  for (const a of audit) {
    if (!a.tool_call_id || a.duration_ms == null) continue;
    const end = Date.parse(a.at);
    if (Number.isNaN(end)) continue;
    out[a.tool_call_id] = { start: end - a.duration_ms, end };
  }
  return out;
}
