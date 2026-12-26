import type { ApprovalDecision, AuthProviders, ConversationActivity, DocumentInfo, EvalOverview, EvalRunDetail, ModelOption, MemoryItem, MetricsOverview, RunEvent, Schedule, ServerStatus, Thread, ThreadDetail, ToolInfo, User, AuditEntry } from "./types";

const BASE = "/api";
const TOKEN_KEY = "nexus.token";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Where the login page sends the browser to sign in with Google. */
export const GOOGLE_SIGNIN_URL = `${BASE}/auth/google/start`;

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

function headers(json = true): HeadersInit {
  const h: Record<string, string> = {};
  if (json) h["Content-Type"] = "application/json";
  const t = tokenStore.get();
  if (t) h["Authorization"] = `Bearer ${t}`;
  return h;
}

async function errorFrom(res: Response): Promise<ApiError> {
  let detail = res.statusText;
  try {
    const body = await res.json();
    detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
  } catch {
    /* not JSON */
  }
  if (res.status === 401) onUnauthorized();
  return new ApiError(res.status, detail);
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, {
    method,
    headers: headers(body !== undefined),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw await errorFrom(res);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** POST that answers with an SSE stream; calls onEvent for each event until the stream ends. */
async function stream(
  path: string,
  body: unknown,
  onEvent: (e: RunEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(BASE + path, {
    method: "POST",
    headers: { ...headers(), Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) throw await errorFrom(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value.replace(/\r\n/g, "\n");
    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      const data = block
        .split("\n")
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).trimStart())
        .join("\n");
      if (data) onEvent(JSON.parse(data) as RunEvent); // comment-only blocks are keep-alives
    }
  }
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string; user: User }>("POST", "/auth/login", { email, password }),
  /** Start without signing in, where the server allows it. */
  visitor: () => request<{ access_token: string; user: User }>("POST", "/auth/visitor"),
  me: () => request<User>("GET", "/auth/me"),
  /** Today's questions; `limit` null means unlimited. */
  usage: () => request<{ limit: number | null; used: number }>("GET", "/auth/usage"),
  /** Change the signed-in user's own name or photo (null removes the photo). */
  updateMe: (changes: { display_name?: string; avatar?: string | null }) => request<User>("PATCH", "/auth/me", changes),
  authProviders: () => request<AuthProviders>("GET", "/auth/providers"),
  googleExchange: (code: string) =>
    request<{ access_token: string; user: User }>("POST", "/auth/google/exchange", { code }),

  threads: (q?: string) => request<Thread[]>("GET", q ? `/threads?q=${encodeURIComponent(q)}` : "/threads"),
  createThread: (model: string | null = null) => request<Thread>("POST", "/threads", model ? { model } : {}),
  setThreadModel: (id: string, model: string | null) => request<Thread>("PATCH", `/threads/${id}`, { model }),
  models: () => request<{ default: string | null; options: ModelOption[] }>("GET", "/models"),
  thread: (id: string) => request<ThreadDetail>("GET", `/threads/${id}`),
  threadAudit: (id: string) => request<AuditEntry[]>("GET", `/threads/${id}/audit`),
  renameThread: (id: string, title: string) => request<Thread>("PATCH", `/threads/${id}`, { title }),
  deleteThread: (id: string) => request<void>("DELETE", `/threads/${id}`),
  stopRun: (id: string) => request<{ stopped: boolean }>("POST", `/threads/${id}/stop`),

  sendMessage: (id: string, content: string, onEvent: (e: RunEvent) => void, signal?: AbortSignal) =>
    stream(`/threads/${id}/messages`, { content }, onEvent, signal),
  retry: (id: string, content: string | null, onEvent: (e: RunEvent) => void, signal?: AbortSignal) =>
    stream(`/threads/${id}/retry`, content ? { content } : {}, onEvent, signal),
  answerApprovals: (
    id: string,
    decisions: Record<string, ApprovalDecision>,
    onEvent: (e: RunEvent) => void,
    signal?: AbortSignal,
  ) => stream(`/threads/${id}/approvals`, { decisions }, onEvent, signal),

  servers: () => request<ServerStatus[]>("GET", "/servers"),
  tools: () => request<ToolInfo[]>("GET", "/tools"),
  restartServer: (name: string) => request<ServerStatus>("POST", `/servers/${name}/restart`),
  documents: (threadId?: string) =>
    request<DocumentInfo[]>("GET", `/documents${threadId ? `?thread_id=${threadId}` : ""}`),
  uploadDocument: async (file: File, threadId?: string): Promise<DocumentInfo> => {
    const form = new FormData();
    form.append("file", file);
    if (threadId) form.append("thread_id", threadId);
    const res = await fetch(BASE + "/documents", { method: "POST", headers: headers(false), body: form });
    if (!res.ok) throw await errorFrom(res);
    return (await res.json()) as DocumentInfo;
  },
  speech: () => request<{ enabled: boolean }>("GET", "/speech"),
  /** The text of a voice recording ("" when nobody speaks). */
  transcribe: async (recording: Blob): Promise<{ text: string }> => {
    const form = new FormData();
    form.append("file", recording, "voice");
    const res = await fetch(BASE + "/speech/transcribe", { method: "POST", headers: headers(false), body: form });
    if (!res.ok) throw await errorFrom(res);
    return (await res.json()) as { text: string };
  },
  deleteDocument: (id: string) => request<void>("DELETE", `/documents/${id}`),
  /** The picture of an image upload, as an object URL (revoke it when done). */
  documentImage: async (id: string): Promise<string> => {
    const res = await fetch(BASE + `/documents/${id}/image`, { headers: headers(false) });
    if (!res.ok) throw await errorFrom(res);
    return URL.createObjectURL(await res.blob());
  },
  /** An uploaded file as uploaded (PDF, text, Office), as an object URL; 404 when not kept. */
  documentFile: async (id: string): Promise<string> => {
    const res = await fetch(BASE + `/documents/${id}/file`, { headers: headers(false) });
    if (!res.ok) throw await errorFrom(res);
    return URL.createObjectURL(await res.blob());
  },
  /** The text read from an uploaded file, page by page. */
  documentText: (id: string) => request<{ pages: string[] }>("GET", `/documents/${id}/text`),
  /** A file the agent made (reports server), e.g. "reports/sales.png", as an object URL. */
  reportFile: async (path: string): Promise<string> => {
    const res = await fetch(BASE + `/files/reports?path=${encodeURIComponent(path)}`, { headers: headers(false) });
    if (!res.ok) throw await errorFrom(res);
    return URL.createObjectURL(await res.blob());
  },
  conversations: (days: number, mine: boolean, q: string) =>
    request<{ scope: "all" | "mine"; conversations: ConversationActivity[] }>(
      "GET",
      `/metrics/conversations?days=${days}${mine ? "&mine=true" : ""}${q ? `&q=${encodeURIComponent(q)}` : ""}`,
    ),
  metrics: (days: number, mine: boolean) =>
    request<MetricsOverview>("GET", `/metrics/overview?days=${days}${mine ? "&mine=true" : ""}`),
  evals: () => request<EvalOverview>("GET", "/evals"),
  evalRun: (id: string) => request<EvalRunDetail>("GET", `/evals/runs/${id}`),
  startEval: (category: string | null) => request<{ id: string }>("POST", "/evals/runs", { category }),
  stopEval: (id: string) => request<{ stopping: boolean }>("POST", `/evals/runs/${id}/stop`),
  schedules: () => request<Schedule[]>("GET", "/schedules"),
  createSchedule: (body: { title: string; prompt: string; at_time: string; days: string; date?: string }) =>
    request<Schedule>("POST", "/schedules", body),
  setScheduleEnabled: (id: string, enabled: boolean) => request<Schedule>("PATCH", `/schedules/${id}`, { enabled }),
  runSchedule: (id: string) => request<{ thread_id: string }>("POST", `/schedules/${id}/run`),
  deleteSchedule: (id: string) => request<void>("DELETE", `/schedules/${id}`),
  memories: () => request<MemoryItem[]>("GET", "/memories"),
  addMemory: (text: string) => request<MemoryItem>("POST", "/memories", { text, kind: "fact" }),
  editMemory: (id: string, text: string) => request<MemoryItem>("PATCH", `/memories/${id}`, { text }),
  deleteMemory: (id: string) => request<void>("DELETE", `/memories/${id}`),
  oauthStart: (name: string) => request<{ authorize_url: string }>("POST", `/servers/${name}/oauth/start`),
  oauthDisconnect: (name: string) => request<ServerStatus>("DELETE", `/servers/${name}/oauth`),
};
