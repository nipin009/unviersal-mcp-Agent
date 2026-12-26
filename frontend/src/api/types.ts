// Mirrors the backend API (nexus.api.*). Keep in sync with serialize.py / runs.py.

export type Risk = "read" | "write" | "destructive" | "external_comm";
export type ApprovalMode = "auto" | "ask" | "always" | "deny";

export interface User {
  id: string;
  email: string;
  display_name: string;
  is_admin: boolean;
  avatar: string | null; // data URL
}

/** Someone who started without signing in; the address is made up. */
export const isVisitor = (u: User) => u.email.endsWith("@visitor.invalid");

export interface Thread {
  id: string;
  title: string;
  model: string | null; // "provider:model"; null = the default model
  unread: boolean; // a scheduled task finished here and the user hasn't opened it yet
  created_at: string;
  updated_at: string;
}

export interface ModelOption {
  id: string;
  provider: string;
  model: string;
  label: string;
  local: boolean;
  default: boolean;
  available: boolean;
  reason: string | null;
  private_model: string | null; // takes over from a hosted model for the user's own data
}

export interface ToolCall {
  id: string;
  name: string;
  args: Record<string, unknown>;
}

// `at`: when the message joined the conversation (ISO 8601); absent on older messages.
export type Message =
  | { id: string | null; at?: string; role: "user"; content: string }
  | { id: string | null; at?: string; role: "assistant"; content: string; tool_calls: ToolCall[] }
  | {
      id: string | null;
      at?: string;
      role: "tool";
      tool_call_id: string;
      name: string;
      status: "success" | "error";
      content: string;
      truncated: boolean;
      images?: string[]; // images the tool returned, shown in the answer
      payment?: Payment | null; // a pending UPI payment the tool started (QR card)
      cards?: ResultCards | null; // what a search or menu found, with photos
      map?: MapData | null; // places or a route to draw on a map
    };

export type ToolMessage = Extract<Message, { role: "tool" }>;

/** Places or a route a maps tool found, drawn on an OpenStreetMap map in the chat. */
export interface MapData {
  kind: "places" | "route";
  points: { lat: number; lon: number; label: string; detail: string | null; google_url: string | null }[];
  route: [number, number][] | null; // [lat, lon] along the route
  mode?: string;
  summary?: string | null; // "12.4 km · 31 min"
  google_url: string | null; // the route in Google Maps
}

/** What a search or menu tool found (Swiggy restaurants, dishes, products), with photos. */
export interface ResultCards {
  kind: "restaurants" | "dishes" | "products";
  items: ResultCard[];
}

export interface ResultCard {
  id: string | null;
  title: string;
  subtitle: string | null;
  image: string | null;
  rating: string | null;
  price: string | null;
  meta: string[];
  veg: boolean | null;
  badge: string | null;
  available: boolean;
  pick: string; // the line put in the message box when the card is clicked
}

/** A UPI payment a tool started and is waiting for (Swiggy: status PENDING_PAYMENT). */
export interface Payment {
  upi_url: string | null; // upi://pay link: scannable by any UPI app
  app_url: string; // the link as the server sent it (opens a UPI app on a phone)
  bridge_url: string | null; // the server's own payment page
  amount: string | number | null;
  order_id: string | number | null;
  status: string | null;
  qr: string | null; // QR code image (path under the workspace, like report files)
}

export interface ApprovalRequestItem {
  tool_call_id: string;
  tool: string;
  server: string | null;
  title: string | null;
  args: Record<string, unknown>;
  risk: Risk;
  approval: ApprovalMode;
  reason: string;
  /** "input": the server itself asks the user to confirm (MCP form elicitation). */
  kind?: "input";
  prompts?: InputPrompt[];
}

/** One question from the server: a form (JSON schema of flat fields) or a URL to open. */
export interface InputPrompt {
  key: string;
  mode: "form" | "url";
  message: string;
  schema?: InputSchema | null;
  url?: string | null;
}

export interface InputSchema {
  type?: "object";
  properties?: Record<string, InputField>;
  required?: string[];
}

export interface InputField {
  type?: "string" | "number" | "integer" | "boolean";
  title?: string;
  description?: string;
  enum?: string[];
  enumNames?: string[];
  oneOf?: { const: string; title?: string }[];
  default?: unknown;
}

export interface InputAnswer {
  action: "accept" | "decline";
  content?: Record<string, unknown>;
}

export interface ApprovalRequest {
  type: "approval_request";
  requests: ApprovalRequestItem[];
}

export interface ThreadDetail extends Thread {
  messages: Message[];
  pending_approval: ApprovalRequest | null;
  running: boolean;
  own_data: boolean; // a tool has read the user's own data: the private model answers, if one is set
}

export type ApprovalDecision =
  | { decision: "approve" }
  | { decision: "approve_session" }
  | { decision: "reject"; message?: string }
  | { decision: "edit"; args: Record<string, unknown> }
  | { decision: "approve"; inputs: Record<string, InputAnswer> };

export interface ServerStatus {
  name: string;
  transport: "stdio" | "http" | "builtin";
  state: "disabled" | "unavailable" | "needs_auth" | "connecting" | "connected" | "failed" | "stopped";
  error: string | null;
  protocol_version: string | null;
  tools: number;
  description: string;
  auth: "none" | "bearer" | "oauth";
  oauth: OAuthGrantInfo | null;
}

export interface ToolCallActivity {
  tool: string;
  server: string | null;
  risk: string | null;
  decision: string;
  status: "success" | "error" | "skipped";
  duration_ms: number | null;
  error: string | null;
  args: string | null;
  result: string | null; // the start of what it returned; null when hidden or not kept
  private: boolean; // it read the person's own data (mail, files, uploads)
}

export interface TurnActivity {
  run_id: string;
  kind: "message" | "approval";
  status: string;
  started_at: string;
  duration_ms: number | null;
  input: string | null;
  output: string | null;
  hidden: boolean; // another person's answer that may hold their own data
  llm_calls: number;
  model: string | null;
  llm_ms: number | null;
  load_ms: number;
  prompt_ms: number;
  gen_ms: number;
  input_tokens: number | null;
  error: string | null;
  tools: ToolCallActivity[];
}

export interface ConversationActivity {
  thread_id: string;
  title: string;
  user_email: string;
  own: boolean;
  last_at: string;
  runs: number;
  tool_calls: number;
  errors: number;
  turns: TurnActivity[];
}

export interface DocumentInfo {
  id: string;
  thread_id: string | null;
  filename: string;
  status: "processing" | "ready" | "error";
  error: string | null;
  pages: number;
  chunks: number;
  size_bytes: number;
  created_at: string;
  kind: "pdf" | "image" | "docx" | "pptx" | "xlsx" | "text";
  unit: "page" | "slide" | "sheet" | "part" | "image";
  notes: string | null; // e.g. which pages were read by OCR
}

export interface TimelinePoint {
  t: string;
  runs: number;
  errors: number;
  tool_calls: number;
  tool_errors: number;
  llm_ms: number;
  input_tokens: number;
  output_tokens: number;
  p50_ms: number | null; // completed answers only
  p95_ms: number | null;
}

export interface EvalMetric {
  key: string;
  name: string;
  group: "Answer quality" | "Agent behaviour" | "Performance";
  weight: number; // percent
  required: number; // 0 to 1
  measures: string;
  method: string;
  judge_check: [number, number] | null; // right ratings, of hand-labelled answers
}

export interface EvalMetricScore extends EvalMetric {
  score: number | null;
  tasks: number;
  lowest: number | null;
  perfect: number;
  met: boolean | null;
}

export interface EvalTiming {
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  llm_ms: number;
  load_ms: number;
  prompt_ms: number;
  gen_ms: number;
}

export interface EvalScores {
  overall: number | null;
  required_overall: number;
  verdict: "pass" | "fail" | null; // null: a partial or unfinished run
  passed: number;
  total: number;
  pass_range: [number, number] | null; // 95% interval of the pass rate
  performance: {
    p50_s: number | null;
    p90_s: number | null;
    p95_s: number | null;
    max_s: number | null;
    total_s: number;
    tool_calls: number;
    tool_errors: number;
    model: (EvalTiming & { tokens_per_s: number | null }) | null;
  };
  metrics: EvalMetricScore[];
  categories: { name: string; passed: number; total: number; seconds_p50: number | null }[];
}

export interface EvalRun {
  id: string;
  status: "running" | "completed" | "failed" | "stopped" | "interrupted";
  source: "admin" | "cli";
  model: string;
  is_full: boolean;
  repeat: number;
  started_at: string;
  ended_at: string | null;
  phase: string | null;
  stop_requested: boolean;
  error: string | null;
  // Once completed. Scores with the weights of that time; runs before 2026-12-27 lack some fields.
  summary: (Pick<EvalScores, "overall" | "required_overall" | "verdict" | "passed" | "total"> & Partial<EvalScores> & { metrics: Pick<EvalMetricScore, "key" | "score" | "weight">[] }) | null;
  setup: Record<string, string | number | boolean | null>;
  planned: number;
  done: number;
}

export interface EvalResult {
  task: string;
  attempt: number;
  category: string;
  request: string;
  passed: boolean;
  failures: string[];
  scores: Record<string, number>;
  reasons: Record<string, string>; // the judge's, by metric
  timing: Partial<EvalTiming>;
  seconds: number;
  steps: number;
  tool_calls: number;
  tool_errors: number;
  answer: string;
  trace: string[];
}

export interface EvalRunDetail {
  scores: EvalScores;
  results: EvalResult[];
  previous: { id: string; started_at: string; tasks: Record<string, Pick<EvalResult, "passed" | "seconds" | "scores">> } | null;
}

export interface EvalTrendPoint {
  id: string;
  started_at: string;
  overall: number | null;
  scores: Record<string, number | null>;
  passed: number;
  total: number;
}

export interface EvalOverview {
  model: string;
  required_overall: number;
  metrics: EvalMetric[];
  categories: { name: string; tasks: number }[];
  blocker: string | null; // why evals can't run on this server
  runs: EvalRun[]; // newest first
  trend: EvalTrendPoint[]; // full runs of the last 30 days, oldest first
}

export interface MetricsOverview {
  scope: "all" | "mine";
  range: { days: number; since: string; bucket: "hour" | "day" };
  totals: {
    runs: number;
    completed: number;
    errors: number;
    cancelled: number;
    awaiting_approval: number;
    running: number;
    p50_ms: number | null;
    p95_ms: number | null;
    llm_calls: number;
    llm_ms: number;
    input_tokens: number;
    output_tokens: number;
    tool_calls: number;
    tool_errors: number;
    tool_ms: number;
    answer_p50_ms: number | null;
    success_rate: number | null;
  };
  timeline: TimelinePoint[];
  models: { model: string; runs: number; errors: number; p50_ms: number | null; p95_ms: number | null; llm_calls: number; input_tokens: number; output_tokens: number; tokens_per_s: number | null }[];
  servers: { server: string; calls: number; errors: number; skipped: number; p50_ms: number | null; p95_ms: number | null; total_ms: number; state: string | null }[];
  tools: { tool: string; server: string | null; calls: number; errors: number; p50_ms: number | null }[];
  approvals: Record<string, number>;
  time_breakdown: { runs: number; llm_ms: number; load_ms: number; prompt_ms: number; gen_ms: number; input_tokens: number; llm_calls: number; tool_ms: number };
  failures: { at: string; kind: "run" | "tool"; thread_id: string | null; run_id: string | null; tool: string | null; server: string | null; error: string }[];
  health: { name: string; state: string; tools: number | null; error: string | null }[];
}

export interface MemoryItem {
  id: string;
  text: string;
  kind: "fact" | "preference" | "instruction";
  created_at: string;
  updated_at: string;
  source_thread: string | null;
}

export interface OAuthGrantInfo {
  owner_user_id: string | null;
  scopes: string[];
  expires_at: number | null;
  refreshable: boolean;
  connected_at: number;
}

export interface ToolInfo {
  name: string;
  server: string;
  tool: string;
  title: string | null;
  description: string;
  risk: Risk;
  approval: ApprovalMode;
  reason: string;
}

export type RunPhase = "preparing" | "thinking" | "tools" | "checking" | "compacting";

/** One tool call from the audit log (GET /threads/{id}/audit). */
export interface AuditEntry {
  at: string; // when it finished
  tool_call_id: string | null;
  server: string | null;
  tool: string;
  decision: string;
  status: string;
  duration_ms: number | null;
}

export type RunEvent =
  | { type: "run_started"; thread_id: string }
  | { type: "phase"; phase: RunPhase }
  | { type: "token"; text: string; message_id: string | null }
  | { type: "tool_call"; id: string; name: string; args: Record<string, unknown>; server: string | null; risk: Risk | null }
  | { type: "tool_result"; tool_call_id: string; name: string; status: "success" | "error"; content: string; truncated: boolean; images?: string[]; payment?: Payment | null; cards?: ResultCards | null; map?: MapData | null; own_data?: boolean }
  | { type: "message"; message: Message }
  | { type: "message_removed"; id: string } // a faulty answer: the model is asked again
  | { type: "approval_required"; requests: ApprovalRequestItem[] }
  | { type: "error"; message: string }
  | { type: "done"; status: "completed" | "awaiting_approval" | "error" | "cancelled" };

export interface Schedule {
  id: string;
  title: string;
  prompt: string;
  at_time: string;
  days: string; // "once" for a one-time task (on_date)
  on_date: string | null;
  timezone: string;
  enabled: boolean;
  when: string;
  next_run_at: string | null;
  last_run_at: string | null;
  last_thread_id: string | null;
  last_status: string | null;
  created_at: string;
}

export interface AuthProviders {
  password: boolean;
  google: boolean;
  free_plan: boolean; // the model's provider may learn from what people write
  visitors: boolean; // people may start without signing in
  admin_sees_private: boolean; // the admin's Activity page shows answers from linked accounts and files too
}
