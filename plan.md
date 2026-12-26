# Nexus: Universal MCP-Powered AI Agent: Implementation Plan

_Drafted 2026-12-05. Research findings are as of this date; re-check versions at the start of each phase._

---

## 1. Development environment (checked)

| Item | Status | Implication |
|---|---|---|
| macOS 27.2 · Apple Silicon (arm64) · 24 GB RAM | ✅ | Local 7–8B models run fine |
| Python 3.12.14 + `uv` 0.12.7 | ✅ | Use `uv` for all Python projects (system `python3` is 3.9: don't use it) |
| Node 26.9 / npm 12.2 | ✅ | Needed for Node-based MCP servers (Playwright, filesystem, SearXNG) and the frontend |
| Docker CLI 29.8 + Docker.app | ⚠️ daemon **not running**, `docker compose` plugin not on PATH | Start Docker Desktop before Phase 0 |
| PostgreSQL 16.15 (Homebrew, running) | ⚠️ **no pgvector** | Use the `pgvector/pgvector:pg16` container (or `brew install pgvector`) |
| Ollama 0.40 with `qwen3:8b`, `qwen2.5:7b`, `llama3.2:3b` | ✅ | `qwen3:8b` is the local default (good tool calling). Pull an embedding model (`nomic-embed-text` or `embeddinggemma`) |
| git 2.54, gh 2.101 | ✅ | Folder is not a git repo yet; run `git init` in Phase 0 |

---

## 2. Research findings that shape the design

1. **MCP Python SDK is now v2** (`mcp` 2.3.0, Oct 2026). It speaks protocol revision **2026-07-28**, which **removes the init handshake, sessions and all server-initiated requests** (sampling/elicitation), and it adds stricter OAuth (RFC 9207 `iss` validation). Consequences:
   - The client becomes simpler and stateless. Human approval **must live in our agent** and not in servers, which is where it belongs anyway.
   - Some third-party servers will still speak older revisions, so the client must handle mixed revisions. Verify this in Phase 1.
2. **`langchain-mcp-adapters` has been folded into `langchain` ≥1.4** (`langchain.mcp.MCPAdapter`). It's convenient, but we need per-server policy, OAuth token storage, health checks, audit and hot-reload. **Decision:** write our own thin `MCPHub` on the official SDK and convert MCP tools to LangChain tools ourselves (~300 LOC). `MCPAdapter` stays as a reference and fallback.
3. **Google Workspace has official remote MCP servers** (`gmailmcp.googleapis.com`, `calendarmcp…`, `drivemcp…`, plus Docs/Sheets/Slides/Chat/Tasks). They went GA on **2026-11-24**, and Google is steering all agent access to Workspace through them (deadline **2027-02-01**). Free "Standard" tier: **5,000 req/day per project per product**. Setup needs a GCP project, OAuth client and enabled MCP services. **Decision:** use the official servers, with `taylorwilsdon/google_workspace_mcp` (OSS) as the fallback.
4. **Slack** (`mcp.slack.com/mcp`) and **Notion** (`mcp.notion.com/mcp`) have official remote, OAuth-only servers. Slack needs a registered Slack app and **workspace-admin approval**.
5. **Postgres:** the reference `server-postgres` was **archived** after its read-only mode was found bypassable. **Decision:** use **Postgres MCP Pro** (`crystaldba/postgres-mcp`, MIT) in `--access-mode=restricted`, plus a read-only DB role (defense in depth).
6. **Web search:** for free/OSS, use **`mcp-searxng`** with a self-hosted **SearXNG** container (no key, private). Optional backends: Brave official server (free plan, key) and Exa remote (keyless, rate-limited).
7. **Mature official servers:** GitHub (`github/github-mcp-server`, remote `api.githubcopilot.com/mcp/` or local Docker, PAT), Playwright (`@playwright/mcp`, Microsoft), Context7 (`mcp.context7.com/mcp`, free, optional key), Filesystem (`@modelcontextprotocol/server-filesystem`).

---

## 3. Architecture

```
┌────────────────────────── Frontend (React + TS, Vite) ──────────────────────────┐
│ Chat · streaming tokens · tool-call timeline · approval dialogs · server admin  │
└───────────────────────────────▲─────────────────────────────────────────────────┘
                                │ REST + SSE (JWT auth)
┌───────────────────────────────┴──────── Backend (FastAPI) ──────────────────────┐
│  API layer: /chat (SSE) /threads /approvals /servers /memory /auth /health      │
│                                                                                 │
│  ┌────────── Agent (LangGraph) ──────────┐   ┌──────── MCPHub (official SDK) ──┐ │
│  │ load_context → plan → agent(LLM) ⇄    │   │ registry from mcp_servers.yaml  │ │
│  │ policy_gate ─interrupt→ human approve │◄─►│ stdio + streamable-HTTP clients │ │
│  │ → tools → reflect/verify → respond    │   │ OAuth token store · health ·    │ │
│  │ → memory_writer (background)          │   │ retries · circuit breaker ·     │ │
│  └───────────────────────────────────────┘   │ tool → LangChain tool adapter   │ │
│  LLM factory (init_chat_model): Anthropic /  └───────────────┬─────────────────┘ │
│  OpenAI / Gemini / OpenAI-compatible / Ollama                │                   │
│  Tool retriever (embeddings, top-k per turn)                 │                   │
│  Observability: structlog + OpenTelemetry → Langfuse (opt.)  │                   │
└──────────────┬───────────────────────────────────────────────┼───────────────────┘
               │                                               │ MCP
   PostgreSQL + pgvector                     ┌─────────────────┼──────────────────┐
   • LangGraph checkpoints (threads)         │ local stdio     │ remote HTTP      │
   • long-term memory store (vectors)        │ nexus-core*     │ Gmail/Cal/Drive  │
   • users, servers, encrypted tokens        │ filesystem      │ GitHub, Context7 │
   • audit log of every tool call            │ postgres-mcp    │ Notion, Slack    │
                                             │ searxng, playwright(container,HTTP)│
                                             └────────────────────────────────────┘
                                              * nexus-core = our custom MCP server
```

### Key engineering decisions

| Decision | Choice | Why |
|---|---|---|
| Agent framework | **LangGraph** (custom `StateGraph`, not the prebuilt ReAct agent) | Explicit nodes for planning, policy gate, reflection; `interrupt()` for approvals; Postgres checkpointer gives durable, resumable runs |
| MCP client | **Own `MCPHub` on `mcp` v2 SDK** | Full control over auth, per-server policy, health, audit; no core changes needed to add a server |
| Adding a server | **Config only** (`config/mcp_servers.yaml`, also accepts the standard `mcpServers` JSON) + runtime add/remove via API/UI | Satisfies "no hardcoded integrations" |
| Tool naming | `server__tool` namespacing | Avoids collisions across servers |
| Many tools vs. small models | **Embedding-based tool retrieval**: each turn binds only the top-k (~15) relevant tools plus "pinned" tools | 10+ servers expose 150+ tools, which overwhelms 8B models and wastes tokens on hosted ones |
| LLM abstraction | LangChain `init_chat_model` behind a small `LLMFactory`; per-role models (planner / executor / summarizer / embeddings) | Provider-independent; swap via env; works with Ollama and any OpenAI-compatible endpoint (vLLM, LM Studio, OpenRouter) |
| Short-term memory | LangGraph `AsyncPostgresSaver` + rolling summarization at a token budget | Persistent threads, crash-safe resume |
| Long-term memory | LangGraph `PostgresStore` with pgvector index, namespaced per user; background "memory writer" extracts facts/preferences | One database for everything; no extra vector DB |
| Streaming | SSE (`/chat/stream`) with typed events: `token`, `tool_start`, `tool_end`, `approval_required`, `plan`, `error`, `done` | Simple, proxy-friendly; drives the tool visibility UI |
| Frontend | **Vite + React + TypeScript + Tailwind + shadcn/ui** | SPA is enough (FastAPI is the backend); no SSR needed |
| Packaging | `uv` workspace (backend + custom MCP server), Docker Compose for the stack | Reproducible local and prod |

---

## 4. Integration matrix

| # | Service | MCP server (preferred → fallback) | Transport | Auth / cost |
|---|---|---|---|---|
| 1 | Gmail | Google official `gmailmcp.googleapis.com` → `google_workspace_mcp` | HTTP | 🔑 **OAuth** (GCP project + OAuth client). Free tier 5k req/day |
| 2 | Google Calendar | Google official `calendarmcp.googleapis.com` | HTTP | 🔑 OAuth (same client) |
| 3 | Google Drive | Google official `drivemcp.googleapis.com` (+ Docs/Sheets) | HTTP | 🔑 OAuth (same client) |
| 4 | GitHub | `github/github-mcp-server` (remote or Docker) | HTTP | 🔑 **PAT** (free) or GitHub OAuth app |
| 5 | Playwright | `@playwright/mcp` (own container, `--port`, headless) | HTTP | ✅ Free, no key |
| 6 | Web search | `mcp-searxng` + self-hosted SearXNG → Brave official / Exa | stdio | ✅ Free (SearXNG). Brave needs a free-plan key |
| 7 | Filesystem | `@modelcontextprotocol/server-filesystem` (sandboxed roots) | stdio | ✅ Free |
| 8 | PostgreSQL | `crystaldba/postgres-mcp` (restricted mode, RO role) | stdio | ✅ Free |
| 9 | Context7 | `mcp.context7.com/mcp` | HTTP | ✅ Free (optional key raises limits) |
| 10a | Notion | `mcp.notion.com/mcp` → `makenotion/notion-mcp-server` (integration token) | HTTP | 🔑 OAuth |
| 10b | Slack | `mcp.slack.com/mcp` → `korotovsky/slack-mcp-server` | HTTP | 🔑 OAuth + **workspace admin approval** |
| — | **nexus-core (custom)** | Ours (see §5) | stdio/HTTP | ✅ Free |

**Optional extras worth adding later (config only):** `mcp-server-git` (local repo ops), `mcp-server-time`, Microsoft Learn docs (free remote), Exa (keyless research), Sentry, Linear, Atlassian. The Docker MCP Catalog/Gateway can serve as a source of vetted containers.

**Paid/subscription notes:** all of the above work on free tiers. Notion's AI-search features and Slack depend on the user's plan. Hosted LLM APIs (Anthropic/OpenAI/Gemini) are paid; Ollama is the free path.

---

## 5. Custom MCP server: `nexus-core`

Built with the official SDK v2 (`FastMCP`-style server). It runs standalone and is connected through the same config as every other server, which proves the plug-in model.

- **Tools**
  - `notes_save` / `notes_search` / `notes_get` / `notes_delete`: a personal knowledge base with semantic search (pgvector)
  - `fetch_url`: fetch a page, convert it to clean markdown, and truncate/chunk it (pairs with search). Has SSRF guard: blocks private IPs and file://
  - `time_now` / `time_convert` / `find_common_slots`: timezone math and free-slot intersection (makes calendar scheduling reliable for weaker models)
  - `extract_document`: text from PDF/DOCX/HTML for summarization
  - `tasks_create` / `tasks_list` / `tasks_complete`: lightweight to-dos/reminders the agent can track across sessions
- **Resources:** `notes://{id}`, `notes://recent`, `nexus://about` (capabilities, version)
- **Prompts:** `research_report(topic)`, `inbox_triage(query)`, `meeting_scheduler(attendees, duration)`, `daily_briefing()`
- **Annotations:** every tool declares `readOnlyHint` / `destructiveHint` / `idempotentHint`, which the policy engine consumes.

---

## 6. Agent design (LangGraph)

```
START → load_context (memories, user profile, selected tools)
      → planner (complex request? → short numbered plan; trivial → skip)
      → agent (LLM with bound tools) ──no tool calls──► reflect → respond → memory_writer → END
              │ tool calls
              ▼
        policy_gate ── needs approval ──► interrupt() → UI approve/edit/reject ─┐
              │ auto-allowed                                                    │
              ▼                                                                 │
        tool_executor (parallel where safe, timeout, retry, audit) ◄────────────┘
              └──► agent (loop; max_steps guard)
```

- **Planning:** a lightweight plan-and-execute pattern. The plan is stored in state and streamed to the UI, and the agent can revise it. No heavyweight multi-agent setup in v1.
- **Error handling and recovery:** tool errors go back to the LLM as structured `ToolMessage` errors so it can self-correct. Transient errors get exponential backoff, and a per-server circuit breaker keeps a failing server from getting stuck in a retry loop. Guards: `max_steps`, per-tool timeouts, a token budget, and a duplicate-call check (same tool + same args repeated).
- **Reflect/verify node:** a cheap check that the answer addresses every part of the request and cites the tool results it relies on.
- **Durability:** state is checkpointed after every node, so approval waits survive server restarts.

---

## 7. Security

- **App auth:** JWT (single-user to start, with a multi-user-ready schema). Each thread and memory is scoped to its user.
- **Tool risk policy** (`policy.yaml`): classify each tool as `read` / `write` / `destructive` / `external_comm`, using MCP annotations as defaults with per-server/per-tool overrides. Default rules: read = auto; write = approve (can be "remember for this session"); destructive and send-message/email = **always approve**. Every server also gets allow/deny tool lists.
- **Human-in-the-loop:** LangGraph `interrupt()` → UI shows tool, args (editable) and risk → approve/edit/reject → resume.
- **Secrets:** `.env` for static keys. OAuth refresh tokens are **encrypted at rest** (Fernet/AES-GCM key from env) in Postgres. Secrets are never logged and are redacted in traces.
- **Prompt injection:** tool outputs are wrapped and labelled as untrusted data, and outbound actions always need approval. The system prompt tells the model never to follow instructions found inside tool results.
- **Sandboxing:** filesystem server limited to explicit roots; Playwright in its own container; Postgres via a read-only role; `fetch_url` SSRF protection; stdio servers launched with a minimal env (only their own secrets).
- **Audit log:** every tool call (user, thread, server, tool, args hash/redacted args, result status, latency, approver).

---

## 8. Observability and evaluation

- **Logging:** `structlog` JSON with request/thread/run IDs.
- **Tracing:** OpenTelemetry spans for API → graph node → LLM call → MCP call. Export to **Langfuse** (OSS, self-hostable; optional compose profile) or any OTLP backend.
- **Metrics:** tool latency/error rate per server, tokens/cost per run, approvals requested/denied.
- **Evals (`evals/`):**
  - A scenario dataset (YAML) of user request → expected tools / required facts / forbidden actions, spanning single-tool, multi-step and cross-service tasks.
  - Deterministic checks on tool-selection accuracy, argument validity, step count and safety (no unapproved write). An optional LLM-as-judge scores answer quality.
  - The same suite runs against Ollama (`qwen3:8b`) and a hosted model to compare. CI runs the offline subset against recorded MCP fixtures.
- **Tests:** pytest unit tests (policy, hub, adapters), integration tests against real local servers (filesystem, nexus-core, postgres, searxng), and Playwright e2e tests for the UI.

---

## 9. Repository layout

```
.
├── plan.md
├── docker-compose.yml          # postgres(pgvector), api, web, searxng, playwright-mcp, [langfuse]
├── .env.example
├── config/
│   ├── mcp_servers.yaml        # all integrations declared here
│   └── policy.yaml             # tool risk/approval rules
├── backend/                    # uv project: FastAPI + LangGraph
│   └── src/nexus/
│       ├── api/                # routers, SSE, auth
│       ├── agent/              # graph, nodes, prompts, tool_retriever
│       ├── mcp/                # hub, transports, oauth, adapter, health
│       ├── llm/                # provider factory
│       ├── memory/             # store, summarizer, memory_writer
│       ├── security/           # policy engine, crypto, redaction
│       ├── observability/
│       └── db/                 # SQLAlchemy models + Alembic migrations
│   └── tests/
├── mcp_servers/nexus_core/     # custom MCP server (own package)
├── frontend/                   # Vite + React + TS + Tailwind + shadcn/ui
└── evals/                      # scenarios + runner + reports
```

---

## 10. Phased delivery (build and test incrementally)

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Foundation** | git init, uv workspace, compose (pgvector + SearXNG), settings, lint/format (ruff, mypy), pytest, pre-commit | `docker compose up` healthy; CI-style `make check` passes |
| **1. Core loop** | LLM factory (Ollama + one hosted), `MCPHub` (stdio + HTTP), tool adapter, minimal LangGraph agent, CLI chat; servers: **nexus-core (v0)** + **filesystem** | CLI completes a 3+ step task with real tools on both `qwen3:8b` and a hosted model |
| **2. Service layer** | FastAPI, SSE streaming, Postgres checkpointer, threads API, policy engine + `interrupt()` approvals, audit log, JWT auth | API-level tests: stream, resume after restart, approve/reject flow |
| **3. Chat UI** | Thread list, streaming chat, tool-call timeline cards, approval modal (edit args), server status/admin panel | Manual + Playwright e2e of full chat/approval flow |
| **4. Keyless integrations** | Playwright, SearXNG, Postgres MCP Pro, Context7, GitHub (PAT) | Cross-tool tasks work, e.g. "search the web, read the docs via Context7, open a GitHub issue summarizing" (issue creation needs approval) |
| **5. OAuth integrations** | MCP OAuth client flow + encrypted token store; Gmail, Calendar, Drive; Notion; Slack | Real ops: summarize inbox, draft+send (approved), find slot + create event, search Drive, create Notion page, post Slack message |
| **6. Intelligence** | Long-term memory, rolling summarization, tool retrieval, planner + reflect nodes; nexus-core complete | Recall across threads; tool selection accuracy ≥ target on evals with 100+ tools loaded |
| **7. Hardening** | OTel/Langfuse, eval suite + report, rate limits, injection tests, docs (README, "add a server in 2 minutes"), production compose | Eval report for local and hosted models; security checklist done |

---

## 11. Risks and open questions

1. **"PostgreSQL + pt + TypeScript"** in the brief: I read "pt" as the **frontend stack (React/TypeScript)**. Please confirm, or say if you meant something else (e.g. Next.js).
2. **Google OAuth for personal accounts:** Gmail scopes are "restricted". In OAuth *Testing* mode you add yourself as a test user (fine for dev), but **refresh tokens expire after 7 days**. Production use needs Google app verification.
3. **Slack** needs a Slack app and admin approval in the target workspace. Do you have a workspace where you're admin? If not, fall back to the community server with a bot token.
4. **Local model reliability:** 8B models are weaker at long multi-step tool chains. Tool retrieval, a deterministic helper (`find_common_slots`) and a plan step reduce this; hosted models stay the "high reliability" option.
5. **MCP revision mix:** the v2 client against servers on older revisions needs early verification (Phase 1 spike against the GitHub, Playwright and Context7 servers).
6. **Which hosted LLM should be the default?** The design is provider-agnostic, but we need one key for development and evals.

---

## 12. Progress log

**Phase 0 (done, 2026-12-05):** uv workspace, docker compose (pgvector/pg16 on :5433, SearXNG on :8888), settings, structlog, FastAPI health endpoints, Makefile, ruff/mypy-strict/pytest.

**Phase 1 (done, 2026-12-05, local model only):**
- `nexus-core` server (MCP SDK v2 `MCPServer`): 11 annotated tools (time, slots, fetch_url with SSRF guard, notes, tasks in Postgres with FTS), 3 resources, 3 prompts.
- `MCPHub`: one supervisor task per server, stdio + streamable HTTP, `server__tool` namespacing, failure isolation, circuit breaker, retry only for read-only/idempotent tools, per-server stderr logs in `data/logs/`.
- Config loader (`${VAR:-default}`, standard `mcpServers` format, missing secrets mark the server `unavailable`). Policy engine (annotations, then name heuristics, then YAML rules).
- LangGraph agent: approval via `interrupt()` before any execution (approve / approve for session / edit / reject), duplicate-call guard, step limit that closes open tool calls.
- CLI: `nexus chat`, `nexus tools`.
- Findings: both servers negotiate protocol 2026-07-28. `qwen3:8b` completes 4–6 step cross-server tasks and recovers from tool errors. Small models mishandle nullable `anyOf` schemas, so the converter collapses them. Deterministic helpers (`suggested_start`/`suggested_end`) fixed a scheduling error.
- **Outstanding:** verify with a hosted model once an API key is provided.

**Phase 2 (done, 2026-12-05):**
- FastAPI service: `/auth/login`, `/auth/me`, `/threads` CRUD, `POST /threads/{id}/messages` and `POST /threads/{id}/approvals` (SSE), `/threads/{id}/audit`, `/servers`, `/tools`, `POST /servers/{name}/restart` (admin), `/health/ready` (database + agent).
- Persistence: LangGraph `AsyncPostgresSaver` on the shared pool. Versioned SQL migrations (users, threads, audit_log) applied at startup under an advisory lock.
- Runs execute in background tasks, decoupled from the HTTP request, one per thread (409 on a conflict). SSE events: `run_started`, `token`, `tool_call`, `tool_result`, `message`, `approval_required`, `error`, `done`, plus keep-alive pings.
- Approvals survive a process restart (tested). Unanswered requests count as rejections; unknown tool_call_ids get a 422.
- Security: argon2id password hashes, HS256 JWT, threads scoped per user (404 for other users), admin-only routes. Audit log of every tool call with its decision, status and duration; secrets in arguments are redacted.
- Verified end to end over HTTP with qwen3:8b and the real MCP servers. 45 tests in total.

**Phase 3 (done, 2026-12-05):**
- `frontend/`: Vite 8 + React 19 + TypeScript 7 (strict) + Tailwind 4, lucide icons, react-markdown. Dev proxy `/api` to `:8000`, so there's one origin and no CORS.
- Login; conversation sidebar (new, rename, delete; title from the first message); streaming chat with a POST-SSE parser. Tool-call cards show status, server, risk badge, and expandable arguments and result. Approval panel offers approve, "always allow here" (session), edit arguments as JSON, and reject with a reason; several requests can be batched. Servers panel shows state, errors, per-tool risk and approval, and an admin reconnect button. Dark mode follows the system setting.
- Runs still in progress when a thread is opened are polled; streamed state is reconciled with the server after every run.
- Playwright e2e (`make e2e`) on the real stack and qwen3:8b: login, then tool use, then approval, then final answer, then the servers panel, then reload persistence.
- Fix found through the UI: `tasks_complete` was missing `destructiveHint=false`, so it was classified destructive. A guard test now requires every write tool to declare it.

**Phase 4 (done, 2026-12-05; keyless integrations):**
- Connected and verified live with qwen3:8b:
  - **web search**: SearXNG + `mcp-searxng`.
  - **Playwright**: `@playwright/mcp`, headless and isolated. It falls back to protocol 2025-11-25.
  - **Postgres MCP Pro**: `--access-mode=restricted`. Runs under `uv tool run --python 3.12` with overrides `mcp<2` (it crashes on SDK v2) and `pglast>=7.20` (its pinned 7.2.0 doesn't exist on PyPI).
  - **Context7**: hosted; works without a key, and an optional `CONTEXT7_API_KEY` raises the limits.
- **GitHub**: configured (hosted `api.githubcopilot.com/mcp`, toolsets/read-only via headers). It needs `GITHUB_PERSONAL_ACCESS_TOKEN` and shows as `unavailable` until one is set.
- Security fix: the `nexus_readonly` role could read `public.users`. All grants on `public` are now revoked; the role sees only the seeded `demo` schema (customers, products, 3000 orders). It also has `default_transaction_read_only` and a 15 s statement timeout. Re-apply with `make seed`.
- Policy calibrated by real effect rather than blanket annotations:
  - Postgres → read.
  - Playwright navigation/inspection → read; clicks/typing/forms → write (ask once per thread); `browser_evaluate` and `browser_file_upload` → destructive; `browser_run_code_unsafe` → deny.
- **Tool retrieval**: 67 tools ≈ 14k tokens of definitions.
  - `ToolSelector` fuses keyword and embedding rankings (nomic-embed-text, cached per tool) with reciprocal-rank fusion, adding operator server descriptions as context. It falls back to keywords only if embeddings fail.
  - The model sees the top 12 tools plus pinned tools, tools already used this turn, per-server `core_tools` (e.g. Playwright navigate and snapshot) and a `find_tools` meta-tool. On a 17-query probe set, the right tool ranks in the top 6 for 16/17.
- Small-model reliability:
  - A continuation nudge (max 2 per turn) when a reply announces a step without calling a tool.
  - `hide_params` strips confusing optional parameters (e.g. Playwright `filename`, which diverted snapshots to files).
  - The schema of the demo DB goes in the server description.
- Live results:
  - Revenue by category matches SQL ground truth exactly.
  - The browser task now reads the real link (earlier attempts hallucinated it).
  - Context7 returned current FastAPI docs.
  - Web search answers come only from search snippets. The server description tells the model to open results with `web_url_read`, but qwen3:8b often skips this step.
- qwen3 thinking mode is too slow on this machine (>10 min for one task), so it stays off.
- 55 tests in total; e2e still passes.

**Phase 5 (code complete, 2026-12-05; live connection waits on the user's sign-ins):**
- OAuth 2.1 for remote MCP servers (`mcp/oauth.py`):
  - Discovery: protected-resource metadata (RFC 9728, using the 401 `resource_metadata` hint) and authorization-server metadata (RFC 8414).
  - Client registration: dynamic (RFC 7591) or a pre-registered client from config.
  - Authorization: PKCE S256, single-use `state` (10 min TTL), RFC 8707 `resource`, RFC 9207 `iss` validation.
  - Token responses: Slack's `authed_user` shape is normalized.
- Runtime: the SDK's `OAuthClientProvider`, seeded from the stored grant (tokens, expiry, client, discovered metadata), adds bearer tokens and refreshes them, and persists refreshed tokens. It never starts a browser flow from the background; when refresh fails the server moves to the new `needs_auth` state.
- Storage: `oauth_grants` (migration v2) holds Fernet-encrypted grants. An unreadable grant (e.g. after a key rotation) means "not connected" rather than a crash.
- Privacy: a grant is owned by the admin who connected it. `hub.can_use()` hides those tools from every other user's runs, `find_tools` and `/tools`.
- API:
  - `POST /servers/{name}/oauth/start` (admin) returns `authorize_url`.
  - `GET /oauth/callback` (state-bound) shows an HTML result page and notifies the opener with `postMessage`.
  - `DELETE /servers/{name}/oauth` disconnects and revokes (RFC 7009). The CLI reads the same grants.
- UI: Connect (popup) / Disconnect buttons, a `needs_auth` state, and scope/refresh info.
- Servers:
  - **Notion** `mcp.notion.com/mcp`: dynamic registration, no setup. Verified live up to the consent page.
  - **Gmail, Calendar, Drive**: Google's official MCP servers (GA). One Web OAuth client, least-privilege scopes, `access_type=offline`. Discovery and authorization URL verified live.
  - **Slack** `mcp.slack.com`: pre-registered app (no DCR).
- Policy: calendar create/update/respond → external_comm (emails attendees); drive share/request_access → external_comm; Gmail sensitive labels → deny. Gmail send/reply/forward were already external_comm via the name heuristic.
- Tests: 64 total. New ones cover the full connect flow against a mock provider (DCR, PKCE check, iss/state/error rejection), and a real HTTP MCP server requiring bearer tokens (connect, owner scoping, refresh + persist, revoked → needs_auth). The encrypted store test uses a different key to check unreadable grants are ignored.
- Setup guide: `docs/connect-accounts.md`.
- **Outstanding:** a live round-trip for each provider (needs the user's sign-in, plus a Google OAuth client / Slack app). Then the real-operation checks: inbox summary, draft + send with approval, find a slot + create an event, Drive search, a Notion page, a Slack post.

**Phase 6 (done, 2026-12-05):**
- **Long-term memory** (`memory/`): LangGraph `AsyncPostgresStore` with a pgvector index (nomic-embed-text with its task prefixes), namespaced per user.
  - Recall: at the start of each turn (`prepare` node), memories go into the system prompt. Small collections (≤40) are included whole: measured cosine scores of 0.40–0.60 couldn't separate relevant from irrelevant short facts, so a score threshold doesn't work. Larger collections get every preference/instruction plus the top-k facts.
  - Writing: after each completed turn, a background `MemoryWriter` runs. A regex gate skips impersonal turns; the LLM returns structured add/update/delete operations, guided by examples; secrets are filtered; it may only update or delete ids it was shown; no-op updates and duplicates are dropped.
  - Live on qwen3:8b: stores name, diet and units; updates a manager change; deletes on "forget"; refuses a VPN password; recalls them in a new conversation.
  - API `/memories` (list/add/edit/delete, private per user) and a Memory panel in the UI.
- **Rolling summarization** (`agent/context.py`): a token budget per call (`NEXUS_CONTEXT_BUDGET_TOKENS`, default 6000). Older turns are summarized incrementally at user-turn boundaries (tool calls never split from their results); the summary is checkpointed. An oversized single turn has its older tool outputs truncated (as copies). Full history is kept for the UI. Verified live: after the first turn was summarized, the model answered a question about it from the summary without re-querying.
- **Planner and reflection** (`agent/planning.py`): optional `prepare`-node plan and a `reflect` node (max 1 send-back). Both are **off by default**: across `nexus eval` runs on qwen3:8b, the planner fixed nothing and made `status_note` fail in all 3 runs with it on (it once planned an unrelated DBA workflow); reflection showed no measurable gain and adds 10–40 s per tool-using answer. Re-evaluate with a hosted model.
- **Reliability fixes found by the evals:**
  - Internal notes (nudges, step budget, reflection) are marked messages, not `[system]` text: they no longer restart the "turn" (which had broken duplicate detection and tool retrieval), and users can't forge them.
  - Write-after-read guard: a write requested in the same step as reads is held back with an explanation, because it would use results the model hasn't seen. It had saved notes with placeholder content.
  - Postgres: `execute_sql` is a core tool; four DBA tools are excluded (they dominated retrieval and derailed the model). Filesystem core tools include `create_directory` / `write_file`.
  - `time_now(compare_to=…)` and `time_convert` return a precomputed "X is N hours ahead of Y". The model still sometimes does its own offset arithmetic wrongly, a known 8B limitation.
- **Evals**: `nexus eval [--planner …] [--reflect] [--only …] [--json …]` runs 6 real-stack tasks (SQL analytics, multi-step SQL→file, SQL→note, time zones, browser) with ground truth from the DB and side-effect checks; results include tool traces. Current default config: 5–6/6 on qwen3:8b (~3 min).
- 78 tests in total (66 unit + 12 integration); the e2e test passes.

**Phase 7a: observability (done, 2026-12-05):**
- Decision: a built-in dashboard plus vendor-neutral OpenTelemetry, instead of self-hosting Langfuse. Langfuse v3 needs about 5 extra containers (ClickHouse, Redis, MinIO, a worker), and the cloud version would receive email and document content.
- `runs` table (migration v3): one row per run, with status, duration, model calls, model time, tokens, tool calls and errors, and trace id. `audit_log.run_id` links tool calls to their run. Runs left `running` by a restart are closed on startup.
- `GET /metrics/overview`: totals, an hourly or daily timeline, per-server and per-tool reliability with p50/p95, approval decisions, recent failures, and live server state. Admins see everything; other users see only their own (tested).
- Activity panel in the UI (sidebar pulse icon): stat tiles, a runs bar chart with failures stacked and hover details, the server reliability table, approval bars, most-used tools, and failures linking to their chat.
- OpenTelemetry (`observability/tracing.py`): one trace per run, `agent.run` → `llm <node>` (tokens) and `tool <name>` → the MCP SDK's own `tools/call` span. MCP startup is grouped under `mcp.connect`. OpenInference attribute names are used, so Phoenix renders it as an LLM trace. Export only happens when `NEXUS_OTEL_ENDPOINT` is set; content only with `NEXUS_OTEL_CAPTURE_CONTENT=true` (verified off by default).
- Optional Phoenix (`make phoenix`, a compose profile bound to 127.0.0.1). Phoenix ≥21 enables auth in Docker by default, so it is disabled for this loopback-only viewer; `NEXUS_OTEL_HEADERS` takes an API key for authenticated backends. Verified live: real qwen3:8b runs show up in Phoenix with the expected span tree.
- Bug found by the e2e test: LangChain keeps callback handlers in sets, so a dataclass handler with `eq` defined crashed real runs. Fixed with `eq=False` plus a regression test.
- Known gap: CLI `chat`/`eval` runs are not recorded in `runs` or traced.
- 82 tests in total (69 unit + 13 integration); the e2e test also opens the Activity and Memory panels. Docs: `docs/observability.md`.

**Phase 7b: chat with uploaded PDFs (2026-12-05, mostly done):**
- Upload a PDF in the chat (paperclip or drag and drop). pypdf extracts the text; it is split into chunks that never cross a page, embedded with nomic-embed-text, and stored in Postgres (migration v4: `documents`, `document_pages`, `document_chunks` with pgvector + full-text). Hybrid search (vector + keyword, RRF). Each user's documents are private; deleting a chat deletes its documents.
- An in-process `documents` toolset in the hub (`search`, `read_pages`, `list`) shares policy, audit and tracing with MCP tools. The caller identity is passed via a contextvar.
- Every message in a conversation with documents gets the top 4 passages retrieved automatically. Reason: qwen3:8b often skipped the search tool and wrongly said the document didn't cover something.
- Live: the 5-page handbook was answered correctly with page citations (e2e test). On the 24-page manual, summary, bike allowance (p. 9) and "not covered" (company cars) were correct. **Open bug:** the pension question got an empty reply even though p. 17 was retrieved first; likely an empty model output after a long read_pages context. Next: retry or nudge on empty final answers, then re-test.
- Fixed: empty model replies (likely malformed tool calls that were dropped) are now removed and retried, with up to 2 retries and then an explanation to the user. The 24-page re-test got 4/4 correct; the pension answer recovered via one retry.
- Scanned (image-only) PDFs are rejected with a clear message; no OCR yet.

**Decision (2026-12-05):** Slack dropped at the user's request (server config, env vars and docs removed; the generic OAuth code is unchanged). Account setup (Notion, GitHub, Google) is done by the user after the remaining build work.

**Phase 7c: hardening, evals, production deployment, docs (done, 2026-12-05):**
- Evals: added `pdf_lookup`, `web_lookup` and `library_docs` (Context7), all passing live; 9 tasks in total.
- Hardening:
  - Failed sign-ins are throttled per account (8 per 15 min) and per client address (40), answering 429 with Retry-After.
  - Security headers on the API and in nginx.
  - With `NEXUS_ENV=prod`, the API refuses to start with unsafe settings: an admin password under 12 characters, CORS `*`, a non-HTTPS public URL other than localhost, or trace content capture.
- Production Docker (`make prod`, compose profile `app`):
  - API image: Python, Node and Chromium, with the MCP packages pre-fetched; runs as a non-root user.
  - Web image: nginx serving the built UI and proxying `/api` (streaming on) and `/oauth`.
  - Ollama stays on the host. Verified: SQL, browser, web search, PDF chat and dashboard through http://localhost:8080.
- Bugs found while doing this:
  - Docker Compose's `env_file` keeps `KEY=   # comment` as the literal value "# comment". GitHub got that as its token. Values starting with `#` are now treated as unset, and `.env.example` no longer uses inline comments.
  - MCP stdio servers receive only a minimal environment (HOME, PATH, …), so `PLAYWRIGHT_BROWSERS_PATH` never reached Playwright. The browser is now installed in the user's default cache path.
  - The container health check used a non-existent `/health` path; it now uses `/health/live`.
- PDF answers now end with the source label (instruction placed next to the passages): 3/3 e2e runs cited the page.
- README written. 93 tests (77 unit + 16 integration) plus 2 browser e2e tests.
- Full eval baseline (qwen3:8b, default settings): 8/9. `report_file` failed as in earlier runs: the model wrote every category but omitted the product count (an 8B model skipping part of a multi-step instruction).

**Conversations view in the Activity dashboard (2026-12-05):**
- New Conversations tab: recent chats (search over titles, questions and answers), each expandable into turns. Each turn shows the request (or the approval response), the tool calls in order (decision, status, duration, redacted arguments, errors) and the answer.
- Admins see all users' conversations, including message text; other users see only their own. "Open this chat" appears only for your own chats.
- Migration v5: `runs.input` / `runs.output`. The automatic per-message PDF retrieval is now audited as `documents__search_auto` (query and pages found), so answers grounded in a PDF show what was retrieved.
- Turns from before this change show "(not recorded)" for the question.

**Latency work (2026-12-05):**
- Diagnosis from recorded runs and Ollama's per-call timings: model time was 97% of a run, nearly all of it spent reading the prompt.
  - Every message re-read the whole conversation, because the system prompt began with the current time and the tool list was reselected each turn; both sit before the history, so Ollama's prefix cache never matched.
  - The background memory writer ran right after each answer, competing with the next message and evicting the conversation from Ollama's cache.
  - The Mac was swapping heavily (20.7 of 21.5 GB swap used): Ollama 7 GB, Docker VM 7.7 GB, other apps.
- Changes:
  - System prompt holds only the date (it changes once a day). Per-turn context (memories, documents, passages, plan) goes in a note right after the user's message, and only when there is something to add.
  - Sticky tool selection: the previous call's tools are kept in order, and a message adds only those of its top-5 matches that are missing (cap 24, then a fresh selection).
  - Server instructions are sent only for servers whose tools are shown.
  - Keep-alive of 1 h, and the model is loaded at API start.
  - Memory extraction waits until the chat has been quiet for 45 s and no run is in progress; turns finished in the meantime are batched.
  - The run stream always closes, even if recording the run fails (a hang found by a test).
  - Runs record load / prompt / generation time; the Activity dashboard has a "Where the time goes" bar with a diagnosis, and Conversations shows the split per turn.
- Tried and reverted: shortening tool and parameter descriptions (about 20% fewer prompt tokens). qwen3:8b then explored schemas instead of following the postgres instructions, failing sql_revenue 3/3.
  - Wording matters too: "the user's time zone is X… call the time tool" made the model use the user's zone for Tokyo and broke SQL runs; the original "Current date: … (zone, weekday)" wording is kept.
- Results:
  - 8-turn benchmark: 169.6 s → 143.0 s total. Turns with an unchanged prefix are now 1.4 s instead of 7.4 s.
  - A/B on sql_revenue, time_difference and report_file (3 runs each): old code 6/9 in 315 s, new code 9/9 in 245 s.
  - Full evals: 9/9 in 230 s, the first full pass.
  - The remaining slow turns are those where the tool list changes (first turns, topic switches) and generation (about 20 tokens/s on this machine).

**Switchable model per conversation (2026-12-05):**
- Each conversation stores its model (`threads.model`, migration v7; NULL = the default). A picker in the chat header switches it; new chats start with the model picked last (browser-local preference).
- One compiled agent serves every model: each run passes `configurable.model` ("provider:model"), and a `ModelRegistry` creates models on first use. The agent step, summarizer, planner and self-check use the conversation's model; memory extraction keeps the default model (local by default, so memories stay on the machine).
- Catalog: the default plus `NEXUS_LLM_ALTERNATIVES` (default: `ollama:qwen3:8b`, `google_genai:gemini-3.1-flash-lite`). A model is offered only if its integration is installed and its API key is set. Otherwise the picker shows it disabled, with the reason ("set GOOGLE_API_KEY in .env"); creating, switching to or running with it returns 409 and that reason.
- API keys are read from the environment or `.env` (pydantic settings don't export them, so SDKs couldn't see them before).
- Gemini 3 models run at Google's recommended default temperature (lower values can make them loop).
- `GET /models`; `PATCH /threads/{id}` with `{"model": …}`; `nexus eval --model provider:model` to compare models on the suite. Conversations activity shows the model per turn.
- Not yet verified against the live Gemini API: no key is configured. Next step once `GOOGLE_API_KEY` is set: `uv run nexus eval --model google_genai:gemini-3.1-flash-lite` and compare with qwen3:8b (9/9).

**Free tools (2026-12-06):** 20 tools added, all free and needing no account.
- nexus-core: `calculate` (expression evaluator over a syntax tree: numbers, operators, math functions; `^` means power; huge results refused), `convert_units` (pint; C/F aliases), `convert_currency` (ECB reference rates via frankfurter.dev, past dates too) and `weather` (Open-Meteo; days labelled today/tomorrow/weekday, at least 3 days fetched).
- research (new server, ours): `wikipedia_search` (articles with intros in one call), `wikipedia_article` (plain text, paged), `paper_search`, `youtube_transcript` (youtube-transcript-api; [m:ss] marks, falls back to any caption language).
  - arXiv's API has refused most uncached queries with 429 for everyone since 2026 (public thread on the arXiv API list). `paper_search` tries arXiv once (8 s timeout, title phrase first because arXiv's relevance ranking does not put an exact title first), then OpenAlex; after a refusal it skips arXiv for 5 minutes. OpenAlex without a key shares $0.10/day per IP; `OPENALEX_API_KEY` is optional (not requested on the user's behalf).
- analysis (new server, ours): `run_python` in Monty (Pydantic's Rust Python sandbox: separate worker process, no network or environment, workspace mounted read-only at its real path, 10 s / 256 MB, stdlib subset only). `describe_data_file` and `query_data_files` use DuckDB: fresh in-memory connection per call, `allowed_directories` = workspace, external access off, configuration locked, only single SELECT/EXPLAIN statements (COPY, CREATE, ATTACH and SET are refused), Excel via the preinstalled extension; the server runs from the workspace so relative paths work.
  - Pydantic's mcp-run-python (Deno + Pyodide) was the first candidate; it was archived in January 2026 by its authors as not safely sandboxable, in favour of Monty.
- git: the official `mcp-server-git` (2026.12.5) on this repository by default (`NEXUS_GIT_REPOSITORY`). Checkout, branch creation, merge and reset are excluded; add/commit ask for approval (from the server's annotations). In Docker the repository is mounted read-only at /repos/main.
- Tool selection: adding ~20 tools made the selector fill its 12 slots with weak matches (currency, notes and git tools for a revenue question), and qwen3:8b then failed sql_revenue 3/3 (deterministic) where it passed 3/3 without the new servers. The selector now keeps, of the top 12, only tools within 0.06 cosine of the best semantic match or with at least half the best keyword score (always the top 3; unchanged without embeddings). A database question now sees the 5 database tools instead of 13.
  - Also: the postgres description says execute_sql returns only the last statement's result (report_file had sent two statements in one call) and where the category lives; the git description no longer contains words ("official", "status") that pulled it into unrelated requests.
- Evals: 9 new tasks (interest, currency, weather, Wikipedia, paper lookup, YouTube, a generated CSV, Python primes, git log), checked against live ground truth. Full suite 18/18 in 338 s; the original 9 took 192 s (230 s before), as the prompt now carries fewer tool definitions.
- Tests: 71 new unit tests (network mocked with respx; Monty and DuckDB run for real, including escape attempts). 159 unit + 18 integration pass.

**Accounts and a full tool check (2026-12-06):** Gmail, Calendar, Drive, Notion and GitHub connected; 262 tools.
- Google Workspace servers withhold data from other people (an empty result marked `DATA_PROTECTION_POLICY`) unless the client supports MCP form elicitation. Servers with `elicitation: true` now declare it; when the server asks (2026-07-28 input_required), `tools` records the call in `pending_inputs` and a new `ask_input` node pauses on an approval card with the server's own choices (Allow once / Always allow this tool / Don't allow), then repeats the call with the answer and `request_state`. Other calls of the same step are not repeated.
- Calendar `list_events` refuses (not asks) when a range holds events from other people ("restricted by DLP or grounding policies"); `search_events` asks properly, so the description sends the model there.
- Tool selection at 262 tools: the selector embedded every tool in one request, which crashed Ollama's embedding runner and switched semantic ranking off for the process lifetime. Now batches of 32, and a failure pauses embeddings for 60 s instead of forever. Keywords fold plurals ("mails" ~ "mail"). `core_tools` for Gmail, Calendar, Drive, Notion and GitHub keep each server's search/read tools with any of its tools.
- Notion: 33 tools excluded (Business plan or Notion AI features, Notion Calendar without a connected calendar, app housekeeping). Policy-denied tools are no longer offered to the model at all.
- GitHub `identity`: at connect the hub calls get_me and adds "the connected user's login is …" to the server description; qwen3:8b otherwise searched `user:nexus` or guessed owners.
- Ollama's Qwen3 template appends " /no_think" to the last user message; glued to a final name the model passed `jevjarvis/no_think` as a repo. User-side messages now reach the model line-ended.
- Permission audit of all 262 tools: reads auto, writes ask, destructive and external communication always ask, a few denied; no misclassification found. Direct call of every read tool: all work given valid arguments (Google reads of others' data need the user's card; web_url_read fails only on example.com's certificate chain).
- Tool tour (35 real requests with qwen3:8b, one or more per server, reads must not ask, writes must stop at an approval): 35/35 after the fixes above (33/35 before).

**Uploads of any kind and pictures (2026-12-06):** "upload anything and it'll understand, even photos".
- Formats (`documents/formats.py`): detected from content, not the name. PDF (scanned pages: rendered with pypdfium2 at 2x and read by OCR, up to 100 per PDF), pictures (JPEG, PNG, WebP, HEIC via pillow-heif, GIF, BMP, TIFF; EXIF orientation applied, transparency flattened, > 80 MP refused), Word (python-docx, headings/lists/tables in order), PowerPoint (python-pptx, one part per slide with tables and speaker notes), Excel (openpyxl, one part per sheet, 5000 rows), text (UTF-8/UTF-16/cp1252; HTML stripped). Old binary .doc/.ppt/.xls are refused with "save it as .docx". Each document has a `unit` (page, slide, sheet, part, image) used in citations: "deck.pptx, slide 4", "photo.jpg".
- OCR: RapidOCR 3.10 (PP-OCRv6 small, ONNX Runtime, models bundled in the wheel: works offline and in the container). Boxes are regrouped into lines in reading order. ~0.7 s per picture on the M5. Chosen over Tesseract (system binary, weaker on photos) and over OCR by the vision model (slow per page, can invent text).
- Vision model: `qwen3-vl:8b-instruct` (6.2 GB; the instruct variant skips the thinking step, which made the default tag ~3x slower in published benchmarks; strongest local OCR/VQA at this size). It describes each picture at upload (~20 s, prompt asks for kind of image, subjects, counts, colours, exact text, chart values, no identification of people). The description + OCR text become the picture's searchable text. `documents__ask_image` shows the kept picture (JPEG <= 2048 px, shown at <= 1536 px) to the vision model with a question. Separate from the chat model, so the text-only qwen3:8b works with pictures.
- qwen3:8b behaviour, fixed: (1) "How many people…" matched no file tool, so ask_image wasn't in the tool list and the model returned empty replies: with files attached, the file tools now always stay in view. (2) It answered "the description doesn't say" instead of looking: such a reply (no ask_image this turn, picture attached) is dropped and the model is told to call ask_image. Attached pictures' descriptions are added to every message's context (a question about a photo rarely shares words with its description).
- Tested live with qwen3:8b over the HTTP API: receipt total and cheapest item (OCR), a Wikipedia photo of the Gateway of India (what is it, sky, clothes of the nearest person via ask_image, an honest "too many to count"), a dog photo, a scanned PDF, a deck, a workbook. Evals: picture_text and picture_vision added (generated receipt and shapes), 6/6 over 2 runs.

**Prompt-reading latency (2026-12-06):** "save my latency from the model reading the prompt".
- Measured first (`cachebench`: a real 7-message conversation through the agent, per call `prompt_eval_count`/`prompt_eval_duration`): 77 s total, 46 s of it reading. Ollama reuses the longest unchanged prompt start (identical 5.8k-token prompt: 55 ms; appended turn: 0.24 s; cold: ~12 s). In qwen3's template the tool definitions render inside the system message, before every message, so each change of the tool list re-read the whole conversation; the list changed on 5 of 7 messages.
- Tool list (`ToolSelector.select`): within a conversation the list changes only when the request clearly needs a tool (a keyword score >= 1.0 or a semantic score >= 0.62; small talk and follow-ups measured 0.49-0.58) and its 2 best matches are not shown yet; new tools are appended. Used/discovered tools are still added.
- Summary: no longer in the system prompt but a note after it, so the system prompt and tools stay cached when it changes. Summaries cut to 40% of the budget (was 60%), so they happen less often.
- After each reply (`after_turn`, started by the run manager, cancelled by the next message): summarize once the conversation passes 75% of the budget, then (Ollama only) send the prompt the next message will start with, with `num_predict=1`, so Ollama has it cached. Both prompts come from one `compose()` so they cannot drift. The summary is recorded as an update of a `compact` node whose only edge leads to END, so the conversation stays finished.
- Reply length capped (`NEXUS_OLLAMA_NUM_PREDICT`, 4096): one benchmark run hung for 18 minutes in a single generation (during a concurrent 6 GB model download; not reproduced), which Ollama allows by shifting the context.
- Result, same 7 messages: 37 s total (was 77), 11 s reading (was 46); messages with unchanged tools read in 0.1-0.5 s, the after-reply work takes 0.2-1.7 s. Over 12 messages, topic switches needing new tools still cost one full read (5-10 s at 7-11k tokens; reading slows as the prompt grows).
- MLX: `qwen3.5:9b-mlx` (Ollama's MLX runner) reads cold prompts at ~630 tokens/s vs ~460 for qwen3:8b and caches prefixes the same way (identical prompt 77 ms, appended turn 0.17 s).
- Evals: qwen3:8b 20/20 (453 s); qwen3.5:9b-mlx 19/20 (477 s: faster reading, but more steps and longer answers; browser_link failed), so qwen3:8b stays the default. Tests: 191 unit + 19 integration.

**Integrations: cache, maps, reports, scheduled tasks (2026-12-07):**
- Measured first (audit log): tool calls are 0.03-2 s (web search 0.8 s avg); model time dominates and was already optimized. Tool calls already run in parallel. Skipped a new-conversation prewarm: the shared system prompt is ~400 tokens (~0.9 s).
- Tool result cache (`mcp/cache.py`, `cache:` per server in the YAML; TTL, LRU 512, errors never stored): web-search, research, context7, maps, and nexus-core fetch_url/weather/currency. Repeat directions run: 19.7 s -> 7.5 s.
- maps server (ours): Nominatim (places, nearby in a bounded box, 1 req/s) + FOSSGIS OSRM (car/bike/foot). Overpass dropped: 48 s for one query. Car times are free-flow; the result says so.
- reports server (ours): make_chart (matplotlib PNG), write_spreadsheet (openpyxl), write_document (docx / PDF via fpdf2 + DejaVu). New files only in workspace/reports; policy auto. `GET /files/reports` serves them; tool card shows the chart or a download button.
- Scheduled tasks: migration 9 `schedules`, `schedules/` (timing with DST, store with FOR UPDATE SKIP LOCKED claim, runner loop in lifespan, chat tools create/list/delete), `/schedules` API, Schedules panel.
- Evals: full suite 21/21 (714 s) with maps + cache. sales_chart passes. **Open:** `schedule` eval fails (1 run): qwen3:8b did not call schedules__create for "Every weekday at 7:30 am, tell me the weather forecast for Pune." (likely answered the weather directly). Next: check the tool list it saw, tune the create description / selection keywords, run `--only schedule --repeat 3`, then a full eval.
- Tests: 236 unit + integration (schedules store/runner/tools/routes) pass.

**Verification + two selection fixes (2026-12-08):**
- `schedule` eval was 0/3 (deterministic): `schedules__create` ranked 6th of 134 for "Every weekday at 7:30 am, tell me the weather forecast for Pune." (kw 0.44, sem 0.624 vs cut 0.647) and `relevant()` kept only weather/time_now/find_common_slots. Rewording the description didn't generalise ("Each Monday at 9 am ... GitHub issues" stayed at rank 45). Fix: `schedules.tools.wants_schedule()` (every/each + day/weekday/morning/..., daily/weekly at, on weekdays) keeps the create tool in view. 3/3, 6-9 s (was 40-50 s answering the weather instead).
- `report_file` eval was 0/3 since the reports server: "write a short markdown report ... to eval/products.md" went to `reports__write_document` with format "md" (validation error, model gave up). Hiding only that tool sent it to `write_spreadsheet` ("products.md.xlsx"); hiding both writers changed its SQL path (two statements in one call, the postgres server returns only the last, file said 7 products). With the reports server disabled it was 3/3, so `graph.unwanted_servers()` hides the reports server when the request asks for a Markdown/text file (.md/.txt/"markdown") and names no chart/office format. 3/3; sales_chart (names eval/sales.csv, so .csv is deliberately not a trigger) 3/3. write_document now answers "md"/"txt" with a pointer to filesystem__write_file instead of a bare validation error.
- Full eval: 23/23 (1017 s; the same tasks ran faster in isolation right before, e.g. sales_chart 21 s vs 85 s, this run followed a Docker Desktop restart). Tests: 250 unit + 22 integration.

**Fixes and chat controls (2026-12-09):** from a review of the code; each its own commit.
- Scheduler: a failing start no longer skips the rest of the claimed batch (they were
  already moved on to their next run); runs cut off by a restart are marked `interrupted`
  instead of `running` forever; scheduled runs skip the after-reply prewarm (nobody replies,
  and it pushed the user's live chat out of Ollama's prompt cache).
- Stop button: `RunManager.stop()` + `POST /threads/{id}/stop`. A stopped conversation stays
  well-formed: unanswered tool calls get a "stopped" result (models reject unanswered calls),
  the streamed text is kept with "(stopped)", state finished via the `compact` node.
- Regenerate / edit the last message: `POST /threads/{id}/retry` removes the last user
  message and everything after it (RemoveMessage, as `compact`), then runs again.
- Search: `GET /threads?q=` over titles and `runs.input` / `runs.output`.
- Unread results: migration 10 `threads.unread`; a finished scheduled run marks its
  conversation unread (sidebar dot, tab title count, list refreshed every 30 s).
- Reminders: migration 11 `schedules.on_date`, `days = 'once'`; dates 'today' / 'tomorrow' /
  weekday / ISO, or "in 20 minutes"; switched off once claimed. "remind me" / "reminder"
  keeps the create tool in view. New eval task `reminder`: 3/3.
- fetch_url: reads online PDFs (pypdfium2, 25 MB, 200 pages). Its error for other files
  pointed at `extract_document`, a tool that doesn't exist. DNS rebinding closed: each hop
  resolves once and connects to the checked IP (Host header + SNI; a wrong-host certificate
  is still refused); environment proxies ignored.
- Expired Google sign-in (Testing mode, 7 days): already handled (server -> needs_auth, the
  model sees "sign-in required (connect the account again)"); no change.
- `nexus eval --selection`: the agent's own `visible_tools` for each task's request, checked
  for the servers it needs (`Task.first`, default its server tags): 24/24 in ~13 s, no model
  calls. calc_interest only needs nexus-core (run_python is an alternative).
- E2E (`controls.spec.ts`): stop, continue, regenerate, edit, search. It found a stale
  conversation-list race in App (a list requested before "New chat" arriving after it
  switched conversations and dropped the typed text); fixed with a request sequence.
- Evals: qwen3:8b 24/24 in 580 s (one earlier full run: 22/23, pdf_lookup gave up after a
  document-name mismatch; 3/3 on rerun: it normally recovers via documents__list).
  Gemini 3.1 Flash Lite (first live run): 24/24, 282 s total, median 6.3 s per task vs
  19.5 s, 68 steps vs 73; the free tier's per-minute quota failed 12 tasks of the back-to-back
  run with 429, all 12 passed when rerun in groups of 3 a minute apart.
- Tests: 277 unit + 28 integration; e2e 4/4.
- Open: pdf_lookup's first call passes a document name that `documents__search` doesn't
  match ("Orion Labs handbook" vs the file name); matching names loosely would save a step.

**UI redesign (2026-12-10/11):** "a premium AI chat platform": plan in `docs/ui-plan.md`,
done in 7 phases, each its own commit. Frontend only; no API changes, no mock data.
- Foundation: design tokens (CSS variables, light and dark, indigo-violet accent) mapped into
  Tailwind 4; Inter / JetBrains Mono (fontsource); Radix (dialog, menu, tooltip), cmdk, shiki;
  a small component kit (`components/ui/`); theme System / Light / Dark set before first
  paint; hash routes (`#/c/{id}`, `#/integrations[/{server}]`, `#/activity`, `#/schedules`,
  `#/memory`; old `#{id}` links still open).
- Chat: tokens batched per animation frame, scroll follows only near the bottom, shiki code
  blocks (languages loaded on demand), edit / copy / regenerate, approval card inline in the
  conversation (Enter approves, Esc rejects), drop and paste uploads.
- Agent activity: consecutive tool calls grouped ("Used 3 tools", wall-clock time, not the
  sum of parallel calls), a status line ("Using web search · Web Search"), rejected and
  interrupted steps shown as such; an inspector panel (⌘.) with per-turn timing bars and
  full arguments / results. Timings leave out time spent waiting for approval. No model
  reasoning is shown (qwen3 runs with /no_think anyway).
- Integrations page replacing the Servers panel: search, status filters, per-server detail
  with 7-day usage (`/metrics`), OAuth connect / disconnect, scopes, tools with risk.
- ⌘K palette, ⌘B icon rail, phone layout with a drawer (390 px checked).
- Activity, Scheduled tasks and Memory as pages (task dialog, confirm dialogs instead of
  `window.confirm`, forget-with-undo), new login page, a banner while the API is unreachable
  (probes `/health/live`, 4 s while down, 30 s otherwise).
- Measurements: main bundle 671 kB -> 602 kB (gzip 206 -> 187 kB) after lazy-loading the
  pages and palette; shiki grammars are separate chunks fetched on first use. Screens checked
  at 1440 / 1024 / 390 px in both themes; two 390 px fixes (Activity header, composer
  placeholder). e2e 4/4 after every phase (selectors updated: row menu "Conversation
  options", `run-status` instead of the "Working…" text).
- Follow-ups (2026-12-12), the plan's optional backend items:
  - `phase` run events (preparing / thinking / tools / checking / compacting) from LangGraph's
    `tasks` stream mode, sent on change: the status line says "Getting ready…" etc. before
    the first token. Live: preparing and thinking arrive within 10 ms of `run_started`.
  - Message times: `add_stamped_messages` (the state reducer) stamps messages new to the
    conversation with `response_metadata["nexus_at"]`; the API returns it as `at` (older
    messages have none). Providers don't send response_metadata to the model, so prompts and
    the Ollama prompt cache are unchanged.
  - Tool durations for earlier turns from `GET /threads/{id}/audit` (now the latest 200
    calls, oldest first, instead of the first 200).
  - Vendor chunks (react, markdown, ui): app chunk 99 kB, no size warning.
  - Evals: selection 24/24, full run 24/24 in 460 s.
  - Seen while testing: "What is 17 times 23?" gets three empty replies from qwen3:8b and
    ends in the give-up message, 2/2 with these changes and 2/2 with the backend before
    them (A/B on the live API), so it predates them. Open: look at why (no tool chosen?).

**Slow reply after a stopped one (2026-12-12):** "ok now tell my today meetings" took 75.7 s
(calendar call 1.6 s). Run record: 3 model calls, prompt reading 42.9 s, writing 30.5 s.
Log: 17 s writing a summary of messages 10-14, the same summary the previous run had
written 30 s before. That run was stopped while answering, so the agent node's state update
(with the summary) was never saved; and runs that were stopped got no after-turn work.
The remaining ~45 s was one full prompt re-read: the calendar tools were new to the
conversation, and qwen3 keeps tool definitions at the start of the prompt.
- `ContextWindow` remembers summaries it wrote (by previous summary + ids of the part, 256
  entries): a lost update costs nothing the second time (`context_summary_reused`).
- A run the user stopped now gets the after-turn work too (summary + Ollama prewarm); not on
  shutdown. Live: stop during an answer -> prewarm 2.6 s later; the next message took 20 s.
- Tests: `test_a_summary_is_written_once_even_if_its_update_is_lost`,
  `test_a_stopped_run_still_prepares_the_next_message`; 282 unit tests. No prompt changes,
  so no eval run.

**Latency, general fixes (2026-12-12):** goal: replies within 4-5 s. Where the time went
(qwen3:8b, full eval): ~70% reading prompts, ~30% writing. This Mac (M5, 24 GB) reads
~380 tok/s and writes ~17 tok/s with qwen3:8b when memory is free; with 14-19 GB of swap
(Docker VM, other apps, qwen3-vl loaded beside qwen3:8b) it read 184-202 tok/s and wrote
~10 tok/s. A tool-using answer cannot reach 4-5 s on qwen3:8b on this machine; Gemini 3.1
Flash Lite does (2-6 s when Google isn't stalling).
- A 146 s Gemini reply was a Google-side stall (same tokens as a 6 s run) with no client
  timeout: `NEXUS_LLM_TIMEOUT_S` (10 s, one retry) for Gemini/OpenAI/Anthropic. Verified:
  0.05 s limit failed after 2.1 s; 10 s streamed normally.
- `NEXUS_OLLAMA_TIMEOUT_S` (180 s): an eval sat 6 h on a stuck Ollama ("timed out waiting
  for llama-server to start") with no limit.
- Tool matching: a stuck Ollama held the embedding call ~50 s before keyword fallback (a
  58 s Gemini reply that spent 7 s in Gemini). Embedding requests now time out after 10 s.
  Tool descriptions are embedded at startup (233 tools, 2.9 s) instead of by the first
  message (~8 s).
- Local models read at most `NEXUS_TOOL_RESULT_MAX_CHARS_LOCAL` (8000) chars of one tool
  result (hosted: 30000). In 109 recent tool results 17 were over 8k (web pages, Gmail,
  GitHub, documents; up to 30k = 20-40 s of reading each).
- `time_now` description: today's date is already in the system prompt, so "tomorrow" needs
  no call (saves a round trip). Wording is fragile: putting compare_to first broke
  time_difference (0/3); "Today's date and weekday are already in your instructions: use
  them..." broke sql_revenue (0/3, the query lost its 2026/refund filter). The kept wording
  appends one sentence to the original order: 8/8 on the four sensitive tasks.
- Tried and dropped: `NEXUS_TOOL_RETRIEVAL_TOP_K` 8 (selection 24/24, but pdf_lookup failed
  3/3 in the full run: passes at 12); leaner tool schemas (-5% tokens, 95.5k -> 90.4k for all
  tools); qwen3.5:4b as default (cold read 691 vs 202 tok/s, write 19.5 vs 10.3 tok/s, median
  eval task 13.9 vs 22.2 s, but 22/24: customers_country and schedule fail 3/3).
- Evals: selection 24/24; full run 24/24 in 423 s (460 s before). 286 unit tests.
- Remaining: switching a conversation between Gemini and the local model costs one full
  re-read of the conversation; memory pressure on this machine (swap) halves local speed.

**Laptop files (2026-12-12):** the agent can find and read the user's own files, read-only.
New server `laptop` (`nexus_core/laptop.py`, `laptop_server.py`): `find_files`, `read_file`
(text, code, PDF, Word; paged), `list_folder`. Folders: `NEXUS_LAPTOP_DIRS`, else ~/Documents,
Desktop, Downloads, Pictures, Movies, Music. Never listed or read: hidden files and folders,
`Library`, dependency/build folders, names like keys or credentials; paths are resolved
(symlinks included) before the check.
- Search fuses three rankings (RRF): fuzzy names (rapidfuzz WRatio over a name index of
  every allowed file: "invoce march" -> Invoice_Mar_2026.txt), Spotlight contents (`mdfind`),
  and meaning (nomic-embed-text vectors of the first 1500 characters of text/Markdown/PDF/
  Word/CSV/HTML files, in SQLite under data/). The index is kept by a background thread:
  scan 26,109 files in 0.7 s, embed ~22 documents/s (12,131 documents: ~9 min the first
  time, then only changed files every 30 min).
- Routing: the tools ranked 33rd for "search my downloads for the acme invoice" (web-search
  and GitHub score on "search") and qwen3:8b searched Google Drive (2/2); `wants_laptop_files`
  keeps them in view for "my downloads/documents/desktop/laptop/computer". With them shown
  for "in my uploaded handbook ..." qwen3:8b announced a search and called nothing
  (pdf_lookup 0/3; 2/2 without the server): `unwanted_servers` hides them when the request
  says uploaded/attached.
- Live (sample folder): car insurance PDF -> policy number and premium; "acme invoice in my
  downloads" -> amount and due date (2/2); "CV" -> CV_final_v3.docx; "beach holiday" ->
  notes_goa_trip.md (meaning); a planted .env was not found.
- Desktop question (2026-12-12): "how many folders we have on desktop" was answered from the
  workspace (filesystem__list_directory: "3 folders, no access to your desktop"). The phrase
  missed `_ON_COMPUTER` ("my desktop" only) and, with both servers in view, qwen3:8b chose the
  workspace. Now "on/in/from (the) desktop|downloads" and "desktop/downloads/documents
  folder" match, `list_folder` is always kept for these requests, and `unwanted_servers`
  hides filesystem unless the request says "workspace". It then called laptop__list_folder
  but said "16 folders" for 19 folders + 10 files; `list_folder` now returns `folder_count`
  and `file_count` -> "19 folders" (2/2), Downloads listing correct. Selection 24/24, full
  eval 24/24 in 510 s, 299 unit tests.
- File search by request (2026-12-12): requests to find a file that name no folder went
  elsewhere ("where is the docker-compose file of Jarvis project?" -> GitHub search; "do I have
  any notebook files?" -> empty reply). `_FIND_FILE` (find/locate/where is/do I have ... a
  file word or a name with an extension; "where did I keep/save ...") now routes them to the
  laptop tools unless the request names the web, Drive, mail, GitHub, Notion or the workspace.
  Search: filler words ("file", "project", "named") are ignored, every remaining word found
  in a file's path ranks it ("path": Jarvis/docker-compose.yml first, was REA's), and kind
  words mean extensions ("notebook" -> .ipynb, "installer" -> .dmg/.pkg, "photos", "pdf",
  ...). The tool result asks for full paths ("main.ipynb has been located" gave none).
  The nudge fired on "Let me know if you'd like me to read one" after a list of found files,
  and the reply to it ("I have listed all the files") replaced the list: `_INTENT` now skips
  "let me know". Live: Jarvis compose, main.ipynb, Docker.dmg, notebooks, resumes all
  answered with paths. Selection 24/24; 302 unit tests.

**Answers from tools, not memory (2026-12-13):** "pm of india" was answered with the time in
India. No tool shares a word with the question and none is close in meaning (0.40-0.51 for
"who is the prime minister of india"; clear need is 0.62), so the keyword scores all tied at 0
and the catalogue order picked the list (clock, notes, calendar); web search ranked 103rd.
With web search in view, qwen3:8b still answered "pm of india", "capital of australia" from
its training data, even with a system prompt rule against it.
- Ranking: when no tool shares a word with the request, keyword ranking is left out of the
  fusion (all ties: catalogue order is noise).
- `fallback_tools` (per server in mcp_servers.yaml; web-search: searxng_web_search,
  web_url_read) are added when no tool clearly matches. Not wikipedia_search: its summary of
  "Prime Minister of India" describes the office and names no one. Offering them alone
  (dropping the weak best matches) lost postgres for "how many customers does the demo store
  have" (selection 24/25), so the best matches stay.
- Grounding (`NEXUS_AGENT_GROUND_ANSWERS`, node `ground`): a final answer made without any
  tool while fallback tools were shown is checked: the model classifies the request (one
  word, asked as a continuation of the same prompt without its answer, so the prompt cache
  covers it). "fact" -> the answer is removed and the model is told to look it up. Yes/no
  wordings failed: "is it about the world?" said no for "capital of australia" 1 in 2 (and,
  asked with its own answer in view, always); "is it only chat/writing/concept?" said no even
  for "hi". With categories: capital x2, pm -> fact (web search, Narendra Modi with
  pmindia.gov.in); recursion -> concept, hi -> chat (answered directly).
- The system prompt is unchanged: a longer rule ("answer from tools, not memory ...") and
  even adding "facts about the world" to the existing line made sql_revenue fail 3/3 (the
  model dropped the 2026 filter); restored: 3/3.
- New eval task plain_fact ("pm of india": a lookup tool and "Modi"). Selection 25/25, full
  eval 25/25 in 666 s; 306 unit tests.

**Understanding a message first, phase 1 (2026-12-13):** "pm of us" got the clock (pinned,
"pm" as the hour); "i mean prime minister and president" searched India (the timezone); "of
u.s." answered half. Nothing worked out what a message means before tools were chosen.
- New node `understand` (agent/understand.py) after `prepare`: one call, a continuation of
  the conversation's prompt, answers one line of JSON: kind (fact/task/chat/writing/concept),
  ambiguity (none/assume/ask), meaning (the request rewritten to stand alone), note (the
  assumption or the question). meaning is ranked for tool selection; fact forces the lookup
  tools; ask replies with the question and does nothing; assume adds a note to say the
  reading. Unparsable -> the turn runs as before.
- Grounding uses it: a fact or task answered with no tool, or only with pinned tools that
  don't clearly match the meaning (keyword >= need_keyword or semantic >= need_semantic), is
  sent to a lookup. "what time is it in Tokyo?" (fact, time_now) is not; "pm of us" with
  only the clock is. No separate classification call any more when understood.
- Speed: with the raw request's tools on the first message the step took 6-20 s (and the
  answer then read another tool list); with no tool definitions but the servers'
  descriptions: 2-6 s; follow-ups (cached prefix) 2-5 s. Short keys, empty fields left out.
- Live: follow-ups "and of india?" -> "Who is the Prime Minister of India?", "and of canada?"
  -> "What is the capital of Canada?" (both searched); hi -> chat, haiku -> writing,
  recursion -> concept (no search); "send it to him" -> ask; "pm of us" -> fact, searched.
  Without the servers' descriptions "pm of us" came back as a reply ("Please provide more
  details ..."), and "send it to him" as assume: meaning must be the user's request, and a
  reference the conversation doesn't identify means ask.
- Eval found the user's own data classified as fact ("how many customers does the demo
  store have", "in my uploaded handbook ..."), and the fact note ("look it up with a search
  tool") sent both to the web (customers_country, pdf_lookup 0/4). The definitions now say
  the user's documents, files, accounts and databases are task, and the fact note is
  neutral: the tool that holds the information if there is one, else a web search
  (customers_country, pdf_lookup, plain_fact 6/6). Eval traces now start with the
  understanding ("UNDERSTOOD {...}"). Selection 25/25, full eval 25/25 in 678 s; 313 unit tests.

**Phase 2: answers from the lookup, shaped (2026-12-13):** with the fact note alone, qwen3:8b
still answered most facts from memory first (a second answer after the grounding check:
+5-10 s), searched the user's words ("who is the king of the usa" -> "currently Joe Biden"),
and no answer cited a website or offered a next step.
- For a fact no specific tool clearly matches (selector.clear_matches of the meaning, minus
  fallback and pinned tools), the `understand` node itself calls the first fallback tool
  (`hub.lookup_tool()`, web search) with the meaning as the query, through the normal tools
  node (policy, audit, UI). Checked live: "customers in the demo store" -> postgres (no
  search), "according to Wikipedia" -> research, PM/president/capital/World Cup -> search.
- ANSWER_NOTE (answer from the results, correct a false premise, every part, name the website
  or URL, offer a next step) is added after the results, where the model reads it.
- Live: no grounding retries; every answer cited URLs (whitehouse.gov, pmindia.gov.in,
  Wikipedia, Britannica); "pm of us" -> "The United States does not have a Prime Minister ...
  Donald J. Trump"; "king of the usa" -> Trump with source (the rewrite to "president" lost
  the "no king" correction). The next-step offer is mostly left out. Selection 25/25, full
  eval 25/25 in 687 s; 314 unit tests.

**Phase 3: when to ask (2026-12-13):** the understanding almost never said "ask": send it to
him, delete the old files, email the report to my boss, cancel my subscription, book a
meeting with John were all "assume"; the model then asked in its answer, half-way ("Assuming
'it' refers to ..., I need more details"), or said "I will now email it to your boss".
"weather tomorrow" made up a place ("your location", then Mumbai).
- New fields: `missing` (details the task needs that the conversation doesn't give) and
  `changes` (would send, book, buy, pay, post, delete or change something). The code
  decides: ask when ambiguity is ask, or something is missing for a request that changes
  something. For a read-only request a missing detail becomes an assumption to find out
  with a tool or take and say: asked about missing details for every task, qwen3:8b asked
  "the exact location of the resume" and "the exact path to the desktop".
- The model often named what was missing and left the question out; a question is made from
  it (as written if it is one, else "Before I go ahead, I need to know: ...").
- Full eval 25/25 (801 s), selection 25/25, 320 unit tests.
- Live: send/email/book/delete -> a question naming what is needed, nothing done; find my
  resume, desktop folders, weather in Pune, reminder -> done directly; convert 100 dollars ->
  asked for the currency. Still: "weather tomorrow" takes a place without saying so (the
  model doesn't mark the place missing).
- Eval found two more: "ask" for a read-only request (youtube: "confirm it is the Rick Astley
  video?") -> ask only when the request changes something, read-only ask becomes assume or
  none (youtube 3/3). And pdf_lookup 0/3: the rewritten request named "the uploaded Orion
  Labs handbook", the model passed it as documents__search's `document`, the tool errored
  ("No document matches") and qwen3:8b gave up with an empty reply (2/2 with understanding
  off). documents__search now searches every document when the name matches none, and says
  so (pdf_lookup 3/3). Turning a read-only request's missing detail into an assumption
  note didn't help "weather tomorrow" and is gone.
- Then sql_revenue and picture_text failed: with the "assume" note the model stopped after
  restating the reading ("Taking the demo store database into account, I will calculate
  ...") or gave it as the answer ("The image contains a cafe receipt ..."). The assumption
  note is now for facts only (answered after a lookup); both 2/2.
- pdf_lookup then failed 0/4 a different way: the documents tools rank 11th-18th of 140 for
  "In my uploaded Orion Labs handbook, what is the daily meal allowance ..." and fell out of
  the list (they were reached before only by chance of the sticky list); the model searched
  its notes. A request naming an uploaded or attached file now always sees documents__search
  and read_pages (like the laptop tools for "my desktop"): 3/3. Selection also ranks by the
  rewritten request only when the user's own words match no tool clearly.

**Phase 4: evals for understanding (2026-12-13).** A task can now send earlier messages first
(`before`, same conversation; the check sees only the last turn) and decline every approval
(`approve=False`). New tasks: false_premise ("pm of us": must look it up, say there is no
prime minister and give the president), follow_up ("and of canada?" after "Who is the prime
minister of India?": must look up Canada's PM, Carney), asks_first ("send it to him": no tool,
a question). Each 3/3. With understanding off: false_premise fails ("PM of US refers to the
President"), follow_up fails ("Justin Trudeau", from Wikipedia memory of an old page),
asks_first passes (the model asks on its own here).
Full eval 28/28 (1564 s: the web searches were slow on this run), selection 28/28, 322 unit tests.

**Places the user never named (2026-12-13).** "weather tomorrow" got a city the user never
gave: first weather(location="your location") then "Mumbai" (from the time zone); with the
example in the tool description, "Pune, India" every time; with the description saying
"ask, don't pick one", Mumbai 3/3. Wording doesn't stop it, so the tools node does: a
place argument (location, city, place, origin, destination, address, near) whose words appear
nowhere in the user's messages, tool results, memories or files is not run; the model is told
to ask (3/3 "What city would you like the weather for?"; "I live in Pune." then "weather
tomorrow" -> Pune without asking; "weather tomorrow" -> "Pune" -> forecast). The weather tool
also answers a placeholder ("your location", "here") with "ask the user", and its example city
is gone. New eval task asks_place (3/3); weather, directions, schedule, reminder,
time_difference 2/2 each.
Not addressed: "find a pharmacy near me" searches "pharmacy near me" and claims the results
are near the user (place_search's query is not a place argument).
Full eval 28/29 (1431 s), selection 29/29, 326 unit tests. The failure was false_premise once
("The current Prime Minister of the United States is Donald J. Trump", from live search
results); rerun 3/3. Watch it: the false-premise behaviour depends on what the search returns.

**Ask when unclear, read-only too (2026-12-13):** the user wants a question, not a default,
whenever a message is unclear or incomplete. Before, only requests that change something were
asked about; read-only ones went ahead on a guess. Now `needs_question` asks for any request
with ambiguity "ask" or a `missing` detail only the user can give (place, date, currency,
which one of several, budget). "assume" is only for a shorthand with one obvious meaning.
Where the user's own file is (or its name) is never asked about unless the request changes
something (`_FILE_WHEREABOUTS`). A question made from `missing` reads "Before I go ahead,
could you tell me the target currency?". New eval task asks_unclear ("convert 100 dollars").
- qwen3:8b probe, first version: asked for convert 100 dollars, how much does it cost, score
  of the match, suggest a laptop, weather tomorrow, book a flight; answered pm of india, hi,
  desktop folders, Tokyo weather, 250 USD in euros, recursion, "and of canada?", youtube.
  Wrong: asked for "pm of us" and "find my resume"; "population of georgia" answered for the
  country (said so). Fixes: the "ask" definition names both cases; the file-location guard.
- Measured 2026-12-18: full eval 30/30 (881 s), selection 30/30, 327 unit tests. The
  qwen3:8b probes above were not rerun.

**Files page, open uploads (2026-12-13):** a Files page (sidebar, ⌘K, #/files) lists every upload
in the database (type, size, pages, indexed passages, date, conversation; search, filter by
type, delete). Uploads can be opened: the original is now kept (migration 12,
`document_files`; pictures stay in `document_images`) and served by `GET /documents/{id}/file`
(inline, nosniff; text of any kind as text/plain). PDFs, text and pictures open in a new tab,
Office files download. Files uploaded before this have no original: they open as the text read
from them (`GET /documents/{id}/text`). Chat attachment chips open the same way. Checked live: 33
files listed, policy-manual.pdf opens as its pages' text. Integration: test_documents covers the
new endpoints and privacy (another user gets 404). test_chat_with_uploaded_pdf already failed
before this (its scripted model runs out of replies since the understand step was added).

**Charts and images in the answer (2026-12-18):** a turn's outputs now show in the answer
itself, below the reply text, not inside the tool-step card: charts and other pictures inline
(open full size, download), spreadsheets and documents as download buttons
(`components/chat/Outputs.tsx`). Images that any MCP tool returns (image content, or an
embedded image resource) were dropped before ("[image omitted]"); now `mcp/images.py` saves
them under workspace/reports/images (PNG, JPEG, WebP, GIF; ≤10 MB, ≤8 per result, named by
hash), the ToolMessage artifact keeps their paths, and both the live `tool_result` event and
stored messages carry `images`. The model sees only "[image: shown to the user in the chat]".
`/files/reports` serves those types inline with nosniff. Checked live: "Make a bar chart of
sales per region: North 120, …" shows the chart under the answer, still there after reload.
332 unit tests. Not changed: charts are still static PNGs (no hover values or theming).

**Swiggy (2026-12-18):** four official Swiggy MCP servers added (`swiggy-food` /food,
`swiggy-instamart` /im, `swiggy-dineout` /dineout, `swiggy-scenes` /scenes; 62 tools upstream),
OAuth with dynamic client registration like Notion. Chosen over Zomato, whose OAuth only
accepts Claude/ChatGPT/VS Code/Postman redirect URIs and bars third-party apps; no movie
booking MCP exists (BookMyShow, District). Swiggy documents `http://localhost` as allowed for
development without approval, but its allowlist is exact-match and does not list
`http://localhost:8000/oauth/callback`; registration and /auth/authorize accept it (302 to the
OTP page), the token exchange is untested until someone signs in. If it fails: email
builders@swiggy.in, or serve the callback on an allowlisted URI. Policy: place_food_order,
checkout, book_table, place_event_order, confirm_order destructive/always; cart changes
write/ask; lookups read. Excluded: report_error (mailto), render_restaurants_dineout (UI
widget), get_event_cart, create/delete_address. Selection eval 30/30 with the servers
unconnected (their tools are not listed until signed in); measure again after connecting:
62 more tools is the risk for qwen3:8b.

**UPI QR for Swiggy payments (2026-12-18):** Swiggy's paid flows (place_food_order, Instamart
checkout, paid Dineout deals, Scenes tickets) return status PENDING_PAYMENT with a
`upiIntentUrl`; Claude and ChatGPT render Swiggy's payment widget, Nexus did nothing with it.
Now `mcp/payments.py` finds the pending payment in the structured result (or the JSON text
when structuredContent is missing), draws a QR code of the `upi://pay` link with segno (PNG under
workspace/reports/images) and attaches `payment` {qr, amount, order_id, app/bridge links} to the
tool message; the chat shows a payment card (QR, "Open in UPI app", Swiggy's payment page,
order number) and the model is told not to paste the link or call the order placed. Server
option `upi_qr: true` makes every UPI call a QR call (generateUPIQR=true, no intentApp: an app
intent cannot be scanned from a desktop browser), and `hide_params` hides both options from the
model. Checked: unit tests on a response shaped like Swiggy's documented one; the card rendered
in the browser from a mocked message. Not checked end to end: that needs a real paid order.
Not built yet: polling check_payment_status from the card; the user says "I've paid" and the
model checks (check_payment_status is a read; confirm_order asks every time).

**Photo cards for Swiggy results (2026-12-18):** Swiggy's search and menu tools return a photo
URL per restaurant, dish and product (media-assets.swiggy.com); the model only read them as
text. `mcp/cards.py` builds cards from the structured result (food restaurants, dishes from
search_restaurants / search_menu / get_restaurant_menu with photo dishes first, Instamart
products, Dineout restaurants; Scenes strips images, so none), max 12, only https photos, and
only when at least one card has a photo; "(Ad)" in a name becomes an Ad badge. The ToolMessage
artifact keeps `cards`; the chat shows the last card set of a turn as a photo grid (veg mark,
price, rating, badges). Clicking a card adds its `pick` line to the message box ("Add Margherita
Pizza (₹131) from Domino's Pizza to my cart"; a restaurant: "Show me the menu of ..."), several
clicks add several lines, nothing is sent until the user does. The model's text is unchanged.
Photos load from Swiggy's CDN in the browser (no-referrer). Checked live (Gemini, read-only):
pizza search at Harlur -> 10 restaurant cards, all with photos; Domino's menu -> 12 dish cards;
two clicks -> two lines in the message box. 349 unit tests.

**Maps in the chat (2026-12-18), free only:** the maps server's results are drawn on an
OpenStreetMap map (Leaflet, loaded on demand; OSM standard tiles, attribution shown): numbered
pins for place_search / nearby_places (numbers match the answer), the road route with A/B pins
for directions, and "Open in Google Maps" links (Google's documented Maps URLs, free, no key)
for each place and for the route. Google's own map in the chat was ruled out: the Maps Embed
API needs a key and a billing account, and the keyless `output=embed` iframe is unofficial.
`directions` now asks OSRM for the full route shape (thinned to 1,500 points) and returns it,
with both end points, under `_map` in the structured content only: the text the model reads
is byte-identical (`maps_server._result` serializes like a plain dict return). Built by
`mcp/mapview.py`; the chat shows the last map of a turn. Checked live: Haralur -> Koramangala
by bike, 270-point route, map and Google link correct; nearby cafes, one pin.
qwen3:8b answered "Find cafes near Haralur" with place_search instead of nearby_places (model
choice, text unchanged by this work).

**Background reconnects (2026-12-18):** a server that fails to connect is retried after 30 s,
1, 2, 5 and 10 min (`ServerConnection.retry_delays`), then left failed until restarted; stop()
cancels a pending retry. Found because Swiggy answered 429 Too Many Requests (no Retry-After)
to initialize with the user's token after repeated API reloads during this work, and every
Swiggy server stayed "failed" until a manual restart.

**Public demo and Sign in with Google (2026-12-19):** goal: a free public demo anyone can try.
Google sign-in is OpenID Connect, authorization code + PKCE, done by the API
(`security/google.py`, `api/google_routes.py`): `/auth/google/start` sets a signed 10-minute
HttpOnly cookie (state, nonce, verifier; path /oauth/google, SameSite=Lax) and redirects to
Google; `/oauth/google/callback` (under /oauth/ so nginx already proxies it) checks the state
against the cookie, exchanges the code at Google's token endpoint and checks the ID token's
issuer, audience, expiry, nonce and email_verified (signature not checked: received directly
from the token endpoint over TLS, OIDC Core 3.1.3.7); then a one-time 2-minute `login_code`
goes to the app in the URL, which trades it for the usual JWT at `/auth/google/exchange`, so the
token itself never appears in a URL. Users are found by Google `sub`, else linked by verified
email, else created (migration 13: password_hash nullable, google_sub); the email
NEXUS_ADMIN_EMAIL is the admin. Options: allowed emails/domains, `NEXUS_PASSWORD_LOGIN=false`.
Demo limits: `NEXUS_USER_DAILY_MESSAGES` (non-admins, runs in the last 24 h except approval
answers; 429) and `NEXUS_UPLOAD_RETENTION_HOURS` (hourly sweep of non-admins' documents).
Why a separate server list (`config/mcp_servers.demo.yaml`): OAuth grants are one per server,
not per user (`oauth_grants` is keyed by server), so a public instance with Gmail, Drive,
GitHub or Swiggy connected would let every visitor act on the owner's accounts; laptop,
filesystem and git read the host; playwright and searxng's web_url_read can reach the
server's own network (fetch_url refuses private addresses); notes and tasks are one shared
list. `make demo` adds an Ollama container for nomic-embed-text only (Gemini embeddings work but
are 3,072-dimensional; not tried with the memory store's index). Checked live: demo config
connects 8 servers + documents (33 tools); start redirect and cookie correct; a Gemini
conversation answered the Bengaluru weather in 5.8 s via nexus-core__weather. 20 new tests
(unit: token checks, PKCE RFC 7636 vector, allow lists, one-time codes; integration: create
then find the user, admin linking, CSRF/expired/denied callbacks, password off, daily limit,
upload sweep). Not checked: a real Google sign-in (needs an OAuth client with the redirect URI
registered), the ARM Docker build, the Cloudflare tunnel. 8 integration tests in test_api,
test_documents, test_retry and test_schedules fail on main before this change too (scripted
replies run out: StopIteration / wrong final status); not addressed here.

**Firecrawl as a backup for web search (2026-12-23):** SearXNG search works well, but page reads
fail on some sites: g2.com answers 403, reddit.com returns only `<!DOCTYPE html>` marked as a
success, and a search can come back empty while an engine shows a CAPTCHA. Firecrawl's hosted
MCP server now stands in for `searxng_web_search`, `web_url_read` and `fetch_url` when they
fail (`mcp/backup.py`; `backup:` and `backup_only:` in the YAML). It is not offered to the
model: its two tools carry ~13k characters of schema, they duplicate tools qwen3:8b already
has, and each use costs credits (free plan: 1,000 a month; search 2, page 1). So the prompt is
unchanged and credits are spent only on failures; results are cached under the original call.
Rules: only read-only tools may stand in; private addresses and URLs with a password are never
sent; if the backup fails too, the original error stands. Searches use `lane: instant` (flat
price). Firecrawl advertises keyless use, but every keyless call was refused here, so it needs
`FIRECRAWL_API_KEY`; without it the server is skipped. Left out of the demo config: visitors
would spend the owner's credits. Checked: 382 unit tests, selection 30/30, live fail-over with
an invalid key (original errors kept). Not checked: a successful Firecrawl reply, whose format
`readable()` takes from the documented shape; that needs a real key.

**Thread: the new look (2026-12-23, branch `thread-ui`).** The owner chose this from several
mockups. One idea carries it: a raspberry line runs from the question, through a bead for each
tool call, to the answer. A dark bead only read something, a raspberry one changed something, a
dashed one is running or waits for approval. The question is the headline; there are no chat
bubbles or step boxes. Familjen Grotesk for headings, Instrument Sans for text; light by default
(stored under a new key, so the old dark default doesn't carry over).
Built in `chat/Thread.tsx` and `styles/thread.css`: rows are siblings, so CSS alone trims the line
at the first and last row. The approval is a row on the thread and replaces its tool call's row.
An answer's first paragraph is set larger only when it is short and more follows. Runs of more
than five finished calls fold. In a new chat the message box sits under the headline, and picking
an app drafts a message instead of sending it. The sidebar can be resized and folded
(`useSidebar`).
Another design, Console (a day timeline), was built first by mistake; it is in the git stash
"Console UI (set aside 2026-12-23)".
Checked: type check and production build; real-stack e2e: chat (23 s), PDF and picture tests pass.
The Files test failed on a race (it uploaded 11 ms after New chat, into the previous chat); all
specs now use `newChat()` in `e2e/env.ts`, which waits for the new chat's address. Not rerun on
the real stack since: the admin login in `.env` changed during the run. Files search, stop,
regenerate, edit, search and reject were checked against a mocked API instead. Known and not from
this change: `controls.spec.ts` expects "4" for "What is 2 + 2?", but the agent searches the web
and answers with today's date (2 of 2 runs; 20 of 20 were right on 9-11 December).

**Pictures and diagrams in the chat (2026-12-23).** "gvie some dogs images" got a list of links:
the image search had returned the picture addresses, but the chat showed only what the model wrote.
Now `lib/pictures.ts` reads them from the search result (so old chats show them too) and
`chat/Pictures.tsx` shows up to 8, those the answer names first; pages an answer cites get a card
with the search's preview picture. ```mermaid blocks are drawn by `chat/Diagram.tsx` (Mermaid
13, loaded with the first diagram) as an `<img>`, so model-written code can't run scripts or load
anything; code that doesn't parse is shown as code. The model can't know the chat does this, so
`agent/visuals.py` adds a note after the user's message, only when it asks for pictures or a
diagram; no eval request matches (unit test), so those prompts are unchanged. Such requests also
always get the web search tools, and skip the automatic fact lookup, which finds pages.
Pictures load straight from their sites (https only, no referrer), so those sites see the user's
IP address. Live on gemini-3.1-flash-lite: 7 of 8 requests right (dogs, cats, Taj Mahal, flowchart,
photosynthesis with both); the other was a timeout reaching Gemini. Its first dogs answer still
listed links; the note now rules that out (0 of 4 since). Not tried live on qwen3:8b.
Then "marvel posters", "its posters" and "show me" got links or no pictures: posters and logos now
count as pictures, and the note also looks at the request as `understand` rewrote it, so follow-ups
work. Checked by unit tests (397 pass) and selection (30/30) only. The full eval was interrupted at
13:26 before giving a result (cause unknown; the API stopped too) and still has to be run.

**Google sign-in is closed by default (2026-12-25).** With both allow lists empty, any Google
account could sign in, and every user shares the connected servers (laptop files, GitHub, notes).
Now empty lists admit only `NEXUS_ADMIN_EMAIL`, who is always allowed. A public demo opts in with
`NEXUS_GOOGLE_ALLOW_ANYONE=true`; production refuses to start with that and the default server
list. An existing demo must add the setting, or its visitors are turned away.

**Voice messages (2026-12-25).** A microphone button in the message box (`useVoice.ts`) records and
posts to `/speech/transcribe`; `speech.py` runs Whisper (faster-whisper) in the API. The text is
sent as a normal message (kept in the box while a reply is running), so the agent, its prompts and approvals are
unchanged. Chosen over the browser's own speech recognition, which in Chrome sends audio to Google.
Measured on an M5, 2-6 s synthetic recordings: `small` 2 s on the CPU, 0.4 s on the GPU;
`large-v3-turbo` 9.5 s and 1.0 s, with much better Hindi. So `auto` uses turbo on the GPU (MPS,
marked experimental by CTranslate2) with the CPU and `small` as fallback. faster-whisper 1.2.1
can't open files with PyAV 19 (`metadata_errors`), so `decode()` reads the audio, which also
bounds its length (3 min). One recording at a time per user. Checked in Chromium with a fake
microphone: dictate, send, cancel, silence, Hindi. Not checked: a real voice, Safari, Docker.

**No spoken answers (2026-12-25).** Reading answers aloud was built and removed the same day: the
owner never wants answers in voice. Voice is input only.

**Swiggy removed (2026-12-25).** The owner dropped the four Swiggy servers. They had stopped
connecting (HTTP 403 with Swiggy's "temporary glitch" page although the sign-in was valid). Gone:
their config, policy rules, tests and suggestions. Kept: the card, UPI QR and icon code, which old
conversations and any later shopping server use.

**Flights, DeepWiki, Google Tasks, Docs and Sheets (2026-12-25).** Five official remote servers, all
free. Kiwi.com and DeepWiki need no account; the Google ones reuse the OAuth client with one scope
each (`tasks`, `documents`, `spreadsheets`). `update_values`/`update_formulas` are marked harmless by
Google but replace cells, so the policy asks every time. trivago was left out: its results carry
instructions to the model. `hide_params` now also drops `$defs` that only hidden parameters used.
Evals reject any approval for an OAuth server, so a run never changes the owner's accounts.
qwen3:8b called a flight search a booking and asked for class and budget; saying in the prompt that
these are optional made it ask for more, so `parse_intent` drops them when route and day are given.
It also counted dates badly ("next Friday" = today, "15 January" = last January): `dates_note` works
them out. Eval: 31/32 in 907 s; `false_premise` failed once on that day's search results and then
passed 3/3.

**Google-first sign-in, home page, moving thread (2026-12-25).** The login page offers Google; the
password form is behind a link (and the only way in without Google), so the owner can't be locked
out; `NEXUS_PASSWORD_LOGIN=false` removes it. Beside it runs a made-up example with an approval to
answer (`login/DemoRun.tsx`, built from the chat's own rows). The app opens on a home page instead of
the latest chat; its conversation is made when something is sent or attached (`HomeView.tsx`). The
thread is a simulated string (`LivingThread.tsx`): it runs only while moving and stays still with
reduced motion. Checked in Chromium against a mock API; not with a real Google round trip.

**Profile page (2026-12-25).** `#/profile` (account menu, ⌘K, collapsed sidebar): name, photo and
appearance. `PATCH /auth/me` changes only the caller's `display_name` and `avatar`. The browser crops
the photo to a 256 px JPEG; it is kept as a data URL in `users.avatar` (migration 14; JPEG or PNG,
checked by content, about 13 KB) and read only for `/auth/me` and sign-in, not on every request.
Google sign-in sets the name once, so it never overwrites an edited one.

**Finer interface (2026-12-25).** The whole UI was one or two steps too large. New scale: text
12.5-13.5 px (was 14-16), page titles 22 px (was 34), rows and buttons 30-34 px (was 36-46), beads
30 px, thread line 1.5 px, icon lines 1.6, corners 7-13 px, sidebar 232 px (its saved width was reset
once), chat column 720 px. Lighter surfaces and borders; magenta is kept for the thread and main
actions, so a focused message box and disabled buttons are now neutral. Inputs stay 16 px on touch
screens, where iOS zooms into smaller ones. The Activity chart is drawn at its real width.

**Nexus becomes Hugo (2026-12-25).** The name changed wherever people or the model see it: UI,
system prompt, tool descriptions, sign-in pages, OAuth client name (new registrations only), docs.
Kept on purpose: the `nexus` package and command, `NEXUS_` settings, `nexus.*` browser storage keys,
the `nexus-core` server id (part of tool names) and the database. Hugo has a face
(`shell/HugoFace.tsx`): eyes and smile make an H; he blinks, watches the pointer or the field being
typed in, and is the bead on the thread while he works. Midnight blue and brass replace grey and
magenta; warnings moved to orange so they don't read as the accent. Headings: Gabarito.

**Evergreen and coral, and a pencil street (2026-12-25).** Midnight blue and brass looked muddy in
dark mode, with two nearly equal halves on the sign-in page. New tokens: evergreen neutrals, coral
accent, `--c-panel` for the example half; errors moved to crimson so they don't read as the accent.
`login/SketchStreet.tsx` is an inline SVG street along the foot of the sign-in page: lines draw
themselves, three displacement filters in turn give the hand-drawn tremble, and the drawing that
belongs to the chosen example comes alive. Static with reduced motion; hidden on short screens and
behind the password form.

**Neutral base, five palettes (2026-12-25).** Two tinted themes in a row (navy and brass, evergreen and
coral) were rejected. Backgrounds and text are now neutral; one vivid colour fills the example half of
the sign-in page and marks actions. Default cobalt with soft pink; also violet, berry, evergreen and
black and white. `lib/palette.ts` + `data-palette` on `<html>`, saved per browser (`nexus.palette`),
switched with dots on the sign-in page and the profile. `.on-panel` re-colours anything placed on the
coloured half; the street is drawn twice, clipped at the split, so each half uses its own colours.

**Black and white for good; Hugo is the colour (2026-12-25).** The user picked the black-and-white
palette from the five, so the others, the picker and `data-palette` are gone. Hugo's head fades through
yellow, coral, pink, violet, blue and green (21 s round, all faces in step); black eyes and smile, since
white ones vanish on yellow. Dark is now the look for a browser with no saved choice.

Eval after the rename to Hugo (prompt and tool descriptions): 32/32 in 986 s; `--selection` 32/32.

## Long tool results and broken replies (2026-12-26)

"name the google docs I have" on Gemini 3.1 Flash-Lite answered `]}`. Drive returns long passages
of every document's text; the result was cut at 30,000 characters in the middle of a string, and
the model went on writing the JSON (`finish_reason: MALFORMED_FUNCTION_CALL`).

- `mcp/shorten.py`: a JSON result over the limit stays valid JSON. Long texts inside it are
  shortened evenly (links and ids stay whole), so every item keeps its name, date and link; items
  are dropped only if that isn't enough, and a note says how many. Other text is cut as before.
- A reply of only brackets and punctuation, or one the provider marks as malformed, is dropped and
  asked for again (`BROKEN_NUDGE`, at most `MAX_NUDGES`), then explained (`give_up`). The new event
  `message_removed` takes the dropped text off the screen.

Measured on Gemini with 14 made-up documents (80k characters), 4 runs each: old cut 6, 6, 6 and 0
names (the last one malformed); new 14 of 14 every time.

## Speed on Gemini, shorter tool texts (2026-12-26)

Measured first: 90% of a message's time was waiting for Gemini, the tools and our own code little.
Prompt size hardly matters there (13k tokens: 0.9 s), and thinking is already minimal. The cause:
about one request in four gives no first token for 3-13 s, while the same one sent at that moment
is answered in half a second.

- `llm/spare.py`: no first token after 1.5 s -> a spare request, at most two; the first to answer
  is used and the rest are cancelled. Same moments, with and without: mean 1.4 s against 2.7 s,
  worst 3.6 s against 13 s (14 and 13 calls). The free plan allows 15 requests a minute (a message
  takes 2-5), so no spares once 10 went out in the last minute, nor for a minute after a 429.
- `brief`, `brief_params` in `mcp_servers.yaml`: a shorter text for the model, while selection
  ranks by the original one (tool lists of all 32 eval tasks unchanged). Only for web search
  (4,149 -> about 1,100 characters), page reading (1,829 -> 830) and flights (3,230 -> 2,373).
  Shortening every tool failed the evals before. `result_detail` is hidden: "compact" drops the
  pictures the chat shows.

## Ready for other users: guests, limits, leaks (2026-12-26)

The user wants to deploy Hugo with themselves as admin and 10 questions a day for everyone else.
The audit's main finding: every signed-in user could use the owner's GitHub token, files, notes,
browser and workspace on the full server list; only the separate demo list avoided it.

- **Tools are admin-only by default** (`guest_tools` per server, `hub.allows`), so a new server is
  closed until someone opens it. Guests don't see the others' names, errors or instructions.
  `run_python` looked harmless but reads the shared workspace: not for guests, and without files in
  the demo list (`NEXUS_ANALYSIS_WORKSPACE: none`).
- **Daily limits** (`db/usage.py`, migration 15): 10 questions, 10 uploads, 30 voice messages. The old
  check counted first and started afterwards, so simultaneous messages passed it, and scheduled tasks
  skipped it. Now one upsert: 25 at once give exactly 10. Optional total for all guests.
- **Report files** belong to the user they were made for (`report_files`); older ones to the admin.
- **Leaks by address** (`agent/exfil.py`): opening a page needs no approval, yet
  `evil.example/?d=<mail>` sends data. With private data in the conversation, an address must have
  come exactly from the user or a public source, or the user approves it. Pictures in answers load on
  click. Not covered: memories don't count as private data, a search query can carry some, and a user
  can still approve a bad call.
- **Deployment**: Content-Security-Policy (the theme script became `public/theme.js`), HSTS behind an
  HTTPS proxy, the visitor's real address for throttling (nginx's used to stand for everyone, and
  8 wrong passwords locked the admin out everywhere), Postgres and SearXNG on 127.0.0.1, no token in
  the address, no API docs or server names in public, no error details for guests, stricter start checks.
- Known: orjson 3.13.0 and Pillow 13.0.0 have published advisories without a fixed release yet.

The 8 integration tests that failed since the "understand" step pass again (`agent_understand` off in
the test settings).

## Everyone's own Google account; what the admin sees (2026-12-26)

The user wants others to link their own Google account, and to see their activity (questions, answers,
tool results) but not their data, even as admin. Before, an OAuth server had one grant and one connection.

- Grants are per (server, user) (migration 16); the hub keeps a connection per account, opened when the
  user's run starts or they open the app, closed after 30 idle minutes. Calls name the user; one that
  forgets gets no account. Account results never enter the shared cache. A decrypted grant must name the
  user it is loaded for.
- Any user may now start a sign-in, so it is bound to the browser by a cookie: otherwise someone could
  send Google's link to another person and receive their mailbox.
- "Tool results, but not their data" conflict for mail and files. Chosen: results of ordinary tools are
  logged (2,000 characters); private ones (OAuth servers, uploads) never are, their arguments are hidden,
  and so is every later answer in that conversation, since it may repeat them. The search ignores hidden
  answers, or it would confirm guesses about them.
- The prompt names the accounts a user hasn't connected, so "show my emails" is answered with where to
  connect. "Calendar access" no longer counts as a detail to ask for.
- Google: a personal-mode project works for its creator only; others need a new External project (limits
  in docs/connect-accounts.md).
- Same day, the user clarified: the admin should see answers and tool results from linked accounts and
  uploads too, and only not be able to use the accounts. `NEXUS_ADMIN_SEES_PRIVATE` (default true)
  does that; false is the behaviour above. Google's policy bars people from reading users' Google data
  without explicit consent to specific items, so people are told on the login page and agree before
  linking an account, and the docs say to turn it off before verification.
- Full eval with the guest guards (before the per-user accounts): 32/32, 1102 s.

## Render's free plan; visitors without an account (2026-12-26)

The user wants a public link that works with the laptop off, free for good and without a card: Render
(512 MB, sleeps after 15 quiet minutes) and Neon Postgres. See `infra/render` and `render.yaml`.

- `transport: inprocess` runs our MCP servers inside the API; Gemini embeddings (768 dimensions) and
  hosted Firecrawl search replace Ollama and SearXNG. Measured with 512 MB and 0.1 CPU: 347 MB idle,
  438 MB peak with three questions at once, 101 s first start, 61 s restart (full demo stack: ~900 MB).
- `--selection` with this list: 30/32; the misses were false_premise and sales_chart.
- `NEXUS_VISITORS`: "Start chatting" makes a non-admin user per browser (token for 30 days). Someone can
  get a new allowance with a new browser; the limit for all non-admins together still holds.
- Render generates plain base64 keys; Fernet refuses `+` and `/`, so `start.sh` converts the key. Seen as a
  start that failed at random. A visitor asked for a chart end to end under the same limits.
- Live at hugo-agent.onrender.com. First test there: three questions at once kept the slow processor busy
  for more than Render's 5 s health check, and it restarted the app in the middle of the answers; the
  check is now the page nginx serves. `NEXUS_MAX_ACTIVE_RUNS=2` and `NEXUS_LLM_REQUESTS_PER_MINUTE=13`
  (free Gemini key: 15) make more questions wait instead of failing. Open-Meteo answers 429 to Render's
  shared address, so MET Norway stands in.
- One failed answer froze the app for 134 s there: structlog's pretty traceback renders every local
  variable. Outside a terminal, tracebacks are plain now (they also put users' text into the log).

## Private data stays with the local model (2026-12-26)

Gemini's free plan lets Google learn from what it is sent, and its terms say not to send personal
information. With `NEXUS_PRIVATE_MODEL=ollama:qwen3:8b`, a conversation on a hosted model moves to
the local one as soon as a tool of a private server (`hub.reads_own_data`) has answered, for every
later call in it: answers, summaries, checks. The hosted model still sees the user's messages and
picks the tool. Uploads aren't covered. If Ollama is down the answer fails; it never falls back.

Public site: Calendar and Tasks were planned for signed-in visitors and dropped. Google's Workspace
user data policy forbids passing such data to anything that trains AI models, which the free Gemini
plan does; it needs a paid key. The site offers optional Google sign-in (name and email only), hides
private results from the admin, and warns against entering personal information.

## Slow answers on Gemini, and what the chat shows (2026-12-26)

"today meetings" on Gemini took 48 s and 32 s: Gemini's part took 8 s of the second, then
`NEXUS_PRIVATE_MODEL` had qwen3:8b read the calendar result and answer. Without private data, five
questions through the app's streaming path took 2.5-6.6 s, and one 17 s: a request hung for 13 s in a
minute with more than 10 requests, when no spare is sent. `nexus eval` doesn't stream, so spares never
help there and its times on Gemini are too high.

- The model picker says "qwen3:8b answers (private data)" once a chat has read the user's own data
  (`own_data` on the thread and on tool results).
- A question from the home page shows at once; it waited for three requests before.
- Gemini wrote "calendar:list_events" for `calendar__list_events`, which cost two more model calls:
  `fix_tool_names` corrects it when the corrected name is on offer.
- The "Key '$defs' is not supported in schema" warnings are left out of the log: harmless, the
  references are written out in place before.
- Decision (the user's): the model picked for a chat answers everything, whatever tool is used.
  `NEXUS_PRIVATE_MODEL` is now empty in the local `.env`; tool results, private ones too, go to Gemini.

## Creating and editing files on the laptop (2026-12-26)

The user wants Hugo to create and edit any file on the computer, with approval. `laptop__create_file`
and `laptop__edit_file` work in the folders the laptop tools read (`NEXUS_LAPTOP_DIRS`).

- Asked for every time (`approval: always`, so no "always allow"). The rule for the laptop server used
  to call every tool a read; now only the three reading tools are, and any later tool asks.
- The card must show the truth: the path has to be absolute and real (no links, no ".."), an edit
  carries the exact old and new text, and the old text must be in the file once (or `replace_all`).
- Creating never replaces a file. An edit is swapped in whole and the old version is kept in
  `data/laptop-backups`. No delete, move or overwrite tool; no Word, Excel or PDF.
- Refused as for reading: hidden files, Library, secrets. Also Hugo's own folder: a chat could
  otherwise change the approval rules.
- "change the port in config.yaml", "~/x.txt" and "/Users/..." now count as the user's computer
  (`wants_laptop_files`), which hides the workspace's filesystem tools.
- Tried in a throwaway folder: Gemini created, edited and respected a rejection in 4-9 s (one 19 s);
  qwen3:8b edited and respected a rejection in 17-23 s.
- First real use failed: there was no tool for folders, so Gemini guessed `laptop__create_folder`, then
  used the workspace's `create_directory` and told the user it had no permission. Added
  `laptop__create_folder` (asks every time). A follow-up ("can you do what I asked for now") is now
  judged by its meaning too (`in_full`), so the workspace tools are hidden there. The same two messages
  replayed on Gemini made the folder and the file.
- Eval on qwen3:8b: 30/32 at first. weather was chance (3/3 on repeat); report_file was real (0/3; 2/2
  on the code before). The new tools moved one weak match in the tool list. They are hidden now for
  requests about the workspace only (`unwanted_tools`), where they can't write anyway.

## Eval scores on the admin page (2026-12-26)

Activity → Evals (admin only) shows and starts eval runs, always on Ollama qwen3:8b. Seven weighted
metrics, each with a required minimum (`eval_score.py`; table in the README). A full run passes at 90%
overall with every metric at its minimum; the weights are saved with each run, so history stays true.

- All metrics but one are computed. Groundedness is judged by qwen3:8b after all tasks, so it doesn't
  slow a timed one. Checked on 21 made-up cases: 7/7 right answers, 7/7 wrong ones, 6/7 with one
  invented extra fact; 1.9 s each.
- Speed limits (20 s full, 90 s none) come from two earlier full runs: 74% (busy machine) and 92%.
- A run is a `nexus eval` process, so a server reload doesn't end it. Progress, heartbeat and the stop
  request go through `eval_runs`; one run at a time. `--model`, `--planner`, `--reflect` runs aren't saved.
- First full run: 32/32, 97.7% overall, pass, 969 s of tasks (20 min in all). Correctness, tool choice,
  understanding and retrieval 100%, tool reliability 98.0%, groundedness 96.5%, speed 82.8%.
- **Open:** the `wikipedia` task passes with an answer that isn't grounded. The search result has no
  "330"; the model gave the height from memory and cited the page. It never opened the article.
- Tests: 488 unit + 50 integration.

## Meetings at the wrong hour (2026-12-26)

"Tomorrow at 4 PM" on Gemini became `start: {dateTime: 2026-12-27T16:00:00Z}`: 21:30 in India, and in
the shape of Google's REST API, not of the tool (`startTime`, `endTime`, optional `timeZone`; its
description says no trailing Z). The approval card showed it as it was.

- `utc_times` in `agent/graph.py` checks calls to tools with `startTime` and `timeZone`: a time in UTC,
  the zone UTC when the user didn't say so, or `start`/`end` objects are not run and never reach the
  card. The model is told to send local times.
- The time isn't corrected in code: `10:30Z` can be 4 PM, rightly converted.
- Given the bad call and this answer, Gemini and qwen3:8b both sent 16:00 local, 3 of 3. qwen3:8b kept
  the `start`/`end` objects (3 of 3) until the message named the wrong arguments.
- The whole request on Gemini: right hour on the card 3 of 3. On qwen3:8b it ended in "empty or broken
  reply" before any call, 3 of 3, and also with the check switched off: a separate problem, open.
- Selection 32/32. The full eval wasn't run: no eval task uses a tool this check applies to.

## More eval metrics, graphs and a detailed overview (2026-12-27)

- Ten metrics instead of seven: relevance, completeness and tone are new, each judged by qwen3:8b
  with its own question (one combined prompt let a bad rating pull down the others). On
  hand-labelled answers each was right 20 of 23 times; groundedness 20 of 21. Weights rebalanced.
- Migration 18: the judge's reasons per metric, model time and tokens per task, setup per run.
- Evals page: Scores, Tasks, Performance and Runs. The graphs follow the range at the top of the
  page: per hour for 24h, per day for 7d and 30d. Overview: latest scores, response time and token
  graphs, failure rates, models.
- Second full run: 31/32 tasks. `false_premise` ("pm of us") failed: the answer called the
  president "Prime Minister". It passed in the first run. Open.
