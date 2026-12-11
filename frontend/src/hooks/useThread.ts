import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { ApprovalDecision, ApprovalRequest, Message, RunEvent } from "../api/types";

/** When a tool call started and finished in this tab (ms since epoch); live runs only. */
export interface StepTiming {
  start: number;
  end?: number;
}

/** What the agent is doing right now, from the run's events (never its reasoning). */
export type Phase =
  | { kind: "idle" }
  | { kind: "thinking" }
  | { kind: "tools"; calls: { id: string; name: string; server: string | null }[] }
  | { kind: "writing" }
  | { kind: "approval" };

export interface ThreadView {
  messages: Message[];
  timings: Record<string, StepTiming>;
  activeCalls: { id: string; name: string; server: string | null }[];
  runStartedAt: number | null;
  draft: string; // assistant text streaming in right now
  pending: ApprovalRequest | null;
  running: boolean;
  error: string | null;
  loading: boolean;
}

const EMPTY: ThreadView = {
  messages: [],
  timings: {},
  activeCalls: [],
  runStartedAt: null,
  draft: "",
  pending: null,
  running: false,
  error: null,
  loading: true,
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

  const load = useCallback(async (id: string) => {
    try {
      const t = await api.thread(id);
      if (idRef.current !== id) return;
      setView((v) => ({
        ...v,
        messages: t.messages,
        pending: t.pending_approval,
        running: t.running,
        draft: t.running ? v.draft : "",
        loading: false,
      }));
    } catch (e) {
      if (idRef.current === id) setView((v) => ({ ...v, error: String(e), loading: false }));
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
        case "run_started":
          return { ...v, runStartedAt: Date.now() };
        case "tool_call":
          return {
            ...v,
            timings: { ...v.timings, [e.id]: { start: Date.now() } },
            activeCalls: [...v.activeCalls.filter((c) => c.id !== e.id), { id: e.id, name: e.name, server: e.server }],
          };
        case "tool_result":
          return {
            ...v,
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
          return { ...v, running: false, activeCalls: [] };
        default:
          return v;
      }
    });
  }, [flush]);

  const run = useCallback(
    async (start: (signal: AbortSignal) => Promise<void>) => {
      const id = idRef.current;
      if (!id) return;
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      try {
        await start(ctrl.signal);
      } catch (e) {
        if (!ctrl.signal.aborted) setView((v) => ({ ...v, error: e instanceof Error ? e.message : String(e) }));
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
        draft: "",
        activeCalls: [],
        runStartedAt: Date.now(),
      }));
      return run((signal) => api.sendMessage(id, text, apply, signal));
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
          draft: "",
          activeCalls: [],
          runStartedAt: Date.now(),
        };
      });
      return run((signal) => api.retry(id, content, apply, signal));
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
          : { kind: "thinking" };

  const dismissError = useCallback(() => setView((v) => ({ ...v, error: null })), []);

  return { view, phase, send, answer, stop, retry, dismissError, reload: () => threadId && load(threadId) };
}
