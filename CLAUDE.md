# CLAUDE.md

Hugo: a self-hosted agent that works through MCP servers. (Called Nexus until 2026-12-25; the
code, `NEXUS_` settings, database and repository keep that name.) FastAPI + LangGraph backend,
Postgres with pgvector, React frontend, Docker. The default chat model is local Ollama
`qwen3:8b`; much of the design exists to make that small local model reliable and fast.
README.md is the user guide; plan.md is the design and decision log (append to it after
significant work, with measurements).

## Commands

```bash
make sync          # Python (uv) + frontend (npm) dependencies
make up            # Postgres (port 5433) + SearXNG in Docker; needed for serve and test-int
make serve         # API on :8000 with reload        make web   # UI on :5173
make check         # ruff + mypy (strict) + unit tests: run after every change
make test-int      # integration tests against Postgres
make e2e           # Playwright against the real stack
uv run nexus eval  # 32 real tasks on the real model, ~14 min; --only a,b  --model provider:model
uv run nexus eval --selection   # tool selection only (~15 s, no model calls): run it first
```

Single test: `uv run pytest -q backend/tests/test_latency.py -k prewarm`.

## Layout

- `backend/src/nexus/agent/graph.py`: the LangGraph agent. Nodes: `prepare` (memories, file
  passages, turn context), `agent` (tool selection + model call; prompt built by `compose()`),
  `tools` (policy, approvals, audit), `ask_input` (MCP elicitation), `nudge`, `reflect`,
  `limit`, `give_up`, `compact`. `after_turn` (summary + Ollama prompt prewarm) runs after each reply, started
  by `agent/runs.py` and cancelled by the next message.
- `agent/tool_selection.py`: hybrid keyword + embedding tool retrieval, sticky tool lists.
- `agent/context.py`: context window, rolling summary. `agent/prompts.py`: system prompt.
- `mcp/hub.py`: connects MCP servers from `config/mcp_servers.yaml`; `mcp/local.py`:
  in-process tool sets (e.g. `documents/tools.py`). `mcp/oauth.py`: encrypted OAuth tokens.
- `security/policy.py` + `config/policy.yaml`: tool risk (read / write / destructive /
  external) and approvals.
- `documents/`: uploads (`formats.py` detection and extraction, `ocr.py` RapidOCR,
  `vision.py` vision model, `library.py` storage and hybrid search).
- `db/migrations.py`: numbered migrations, applied at startup. Add a new number; never edit
  an applied one.
- `schedules/`: scheduled tasks (`timing.py` next-run rules, `store.py`, `runner.py` loop
  started in the API lifespan, `tools.py` chat tools). `mcp/cache.py`: per-server tool result
  cache (`cache:` in the YAML; public read-only data only).
- `evals.py`: the eval suite. `eval_score.py`: metrics, weights, required minimums, the qwen judge
  (a new task needs a category there). `eval_store.py` + `api/eval_routes.py`: saved runs, shown in
  Activity → Evals (admin); always Ollama qwen3:8b. `mcp_servers/nexus_core/`: our MCP servers (nexus-core,
  research, analysis, maps, reports, laptop: read-only search of the user's own folders).
- Tests: `backend/tests` (fakes in `fakes.py`: `ScriptedModel`, `FakeHub`), integration tests
  marked `@pytest.mark.integration`.

## Conventions

- Python 3.12, ruff line length 100, mypy strict. Async throughout.
- Tool names are `server__tool`. Tool descriptions and server descriptions in
  `config/mcp_servers.yaml` are prompt text for qwen3:8b: wording changes alter behaviour.
- Settings live in `config.py` (`NEXUS_` env prefix); document new ones in `.env.example`
  and, if user-facing, in the README configuration table.
- Behaviour changes need a unit test; model-facing changes need `uv run nexus eval` to stay
  at 32/32 before they are done (check `--selection` first: it catches a tool that drops out
  of the list in seconds). qwen3:8b failures are often deterministic: run a failing
  task 2-3 times (`--only task --repeat 3`) before concluding anything.

## Things that bit us (keep them true)

- **Prompt cache.** Ollama reuses the longest unchanged prompt prefix. qwen3's template puts
  tool definitions inside the system message, before all messages, so any change of the tool
  list or system prompt makes the model re-read the whole conversation (seconds per 1k
  tokens). Keep the system prompt stable within a conversation, put per-message context after
  the user's message, keep the summary out of the system prompt, and change the tool list
  only when needed (append, don't reorder).
- **`/no_think`.** Ollama's qwen3 template appends " /no_think" to the last user message;
  `_line_ended` adds a newline unless the message ends in `.?!` (always adding it broke the
  sql_revenue eval).
- **Tool selection** is sensitive: too many weak matches made qwen3:8b fail evals. Tune with
  measurements (`relevant()` margins, `need_keyword`/`need_semantic`).
- **Never cut a JSON tool result mid-string**: Gemini goes on writing it (`]}`) instead of
  answering. `mcp/shorten.py` keeps it valid.
- **Ollama replies are capped** by `NEXUS_OLLAMA_NUM_PREDICT`; a looping model otherwise
  generates indefinitely.
- **Tools are admin-only unless `guest_tools` marks them.** Every user shares the servers'
  accounts, files and network. `run_python` reads the whole workspace, so it isn't one. Check
  access with `hub.allows(spec, user_id)`, never `can_use` alone; `test_guest_access.py` lists
  what strangers may get.
- **OAuth servers have one connection per user** (`hub.connection(server, user_id)`). Pass the
  user's id to `list_tools`, `get_tool` and `call_tool`; without one they see no accounts, and
  `None` means the local operator (CLI, evals), never a web user.
- **The admin sees other users' answers and tool results in Activity, but never uses their
  accounts.** `audit_log.private` marks calls that read a user's own data; with
  `NEXUS_ADMIN_SEES_PRIVATE=false`, `metrics_routes.PRIVATE_RUN` hides them, in search too. The
  login page and the connect dialog tell people which it is: keep them true.
- **An address carries data out**: `agent/exfil.py` asks before opening an unknown one after
  private data was read. Mark new servers holding user data `private_data`.
- Embedding calls are batched by 32; a failure pauses semantic ranking for 60 s.

## Rules

- Never commit `.env` or print secrets; scripts read them with `dotenv_values` and never echo
  them. Don't edit `.env` secrets without asking.
- Never answer Google Workspace elicitation prompts (the approval cards) on the user's behalf;
  test scripts decline them.
- Don't perform real write actions on the user's connected accounts (Gmail, Calendar, Drive,
  Notion, GitHub) while testing; only harmless local writes (workspace files, notes) may be
  approved in tests.
- No Slack integration (dropped on purpose).
- Commit only when asked. Remote: `origin` = github.com/nipin009/unviersal-mcp-Agent
  (public since 2026-12-27: no personal data in commits), branch `main`. End commit messages with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
