# Nexus: a universal MCP-powered AI agent

Nexus is a self-hosted AI assistant that does real work through
[Model Context Protocol](https://modelcontextprotocol.io) servers: it queries databases, browses
the web, reads and writes files, runs Python in a sandbox, analyzes CSV and Excel files,
looks things up on Wikipedia, in research papers and in YouTube videos, checks the weather,
reads git history, searches documentation, answers questions about the files and photos you
upload and, once you connect your accounts, uses Gmail, Calendar, Drive, Notion and GitHub. It runs on a local model
by default (Ollama), so your data stays on your machine.

- **Any LLM:** Ollama (default `qwen3:8b`), Anthropic, OpenAI, Google, or any OpenAI-compatible
  endpoint. Switch with one setting.
- **Many MCP servers, discovered at runtime:** tools are found when a server connects; with many
  tools, the relevant ones are picked per request (hybrid keyword + embedding retrieval).
- **Human in control:** every tool call is classified (read / write / destructive /
  sends externally). Writes ask for approval, sending always does, dangerous tools are blocked.
  Every call is audited.
- **Memory:** per-user long-term memory (editable in the UI), plus rolling summaries for long
  conversations.
- **Chat with any upload:** PDFs (scanned ones too), photos, screenshots and other pictures,
  Word, PowerPoint, Excel and text files. Text in pictures and scans is read with OCR, and a
  local vision model describes each picture and answers questions about it. Answers cite the
  file and page, slide or sheet.
- **Observability:** a built-in Activity dashboard, OpenTelemetry traces (optional Phoenix
  viewer), and an end-to-end evaluation suite.

## Quick start (development)

Requirements: Docker Desktop, [uv](https://docs.astral.sh/uv/), Node 22+, and
[Ollama](https://ollama.com) with these models:

```bash
ollama pull qwen3:8b
ollama pull nomic-embed-text
ollama pull qwen3-vl:8b-instruct   # optional (6 GB): describes pictures, answers questions about them
```

Then:

```bash
cp .env.example .env    # fill in NEXUS_SECRET_KEY, NEXUS_JWT_SECRET, NEXUS_ADMIN_PASSWORD
                        # (each secret's line in .env.example shows how to generate it)
make sync               # Python + frontend dependencies
make up                 # Postgres (pgvector) + SearXNG; first start seeds the demo store
make serve              # API on http://localhost:8000
make web                # UI on http://localhost:5173 (in a second terminal)
```

Sign in with `NEXUS_ADMIN_EMAIL` / `NEXUS_ADMIN_PASSWORD`. Things to try:

- "Which 3 product categories made the most revenue in 2026?" (demo store, read-only SQL)
- "Open https://example.com in the browser and tell me where its link goes."
- "Save a note titled 'Ideas' with …" (asks for your approval first)
- Attach a PDF with the paperclip, then ask about it.
- Paste a screenshot or attach a photo: "What's in this picture?", "What's the total on this
  receipt?", "What colour is the car on the left?"
- "How much is 250 US dollars in euros?" · "What's the weather in Pune tomorrow?"
- "Put sales.csv in my workspace … which region sold the most?" (SQL over the file)
- "Use Python to find the sum of all primes below 100000."
- "Summarize https://www.youtube.com/watch?v=…" · "Find the paper 'Attention Is All You Need'."

## Run everything in Docker

```bash
make prod               # builds and starts api + web + postgres + searxng
open http://localhost:8080
```

Ollama keeps running on the host (it needs the GPU); the API container reaches it through
`host.docker.internal`. The git tools see this repository mounted read-only (history and
diffs, no commits); set `NEXUS_GIT_REPOSITORY_HOST` to use another one. The API runs with `NEXUS_ENV=prod`, which refuses to start with unsafe
settings: a short admin password, wildcard CORS, a non-HTTPS public URL other than localhost,
or content capture in traces.

To serve it beyond localhost, put a TLS proxy in front of the `web` service and set
`NEXUS_PUBLIC_URL_PROD=https://your-host` in `.env`. OAuth providers then redirect to
`https://your-host/oauth/callback`.

## Integrations

| Server | Status | What you need |
|---|---|---|
| nexus-core (notes, tasks, time, calculator, unit and currency conversion, weather; our own MCP server) | works out of the box | — |
| research (Wikipedia, research papers, YouTube transcripts; ours) | works out of the box | optional `OPENALEX_API_KEY` |
| analysis (Python sandbox, SQL over CSV/Excel/Parquet/JSON files in `workspace/`; ours) | works out of the box | — |
| Git (official reference server; this repository by default) | works out of the box | optional `NEXUS_GIT_REPOSITORY` |
| Filesystem (sandboxed `workspace/` folder) | works out of the box | — |
| Web search (self-hosted SearXNG) | works out of the box | — |
| Browser (Playwright, headless and isolated) | works out of the box | — |
| PostgreSQL (read-only role, demo schema) | works out of the box | — |
| Context7 (library documentation) | works out of the box | optional `CONTEXT7_API_KEY` raises its rate limits |
| Documents (uploads: PDF, pictures, Word, PowerPoint, Excel, text) | built in | optional vision model (`ollama pull qwen3-vl:8b-instruct`) |
| Notion | needs sign-in | click **Connect** in the Servers panel |
| GitHub | needs a token | `GITHUB_PERSONAL_ACCESS_TOKEN` (free) |
| Gmail, Calendar, Drive | need a Google OAuth client | see [docs/connect-accounts.md](docs/connect-accounts.md) (free) |

The free tools use public APIs that need no key: exchange rates from the European Central Bank
(frankfurter.dev), weather from Open-Meteo, Wikipedia, arXiv (with OpenAlex as a fallback when
arXiv is rate-limiting, which happens often since 2026) and YouTube captions. Python runs in
[Monty](https://github.com/pydantic/monty), Pydantic's sandboxed interpreter: no network, no
environment, read-only access to `workspace/`, 10 s and 256 MB per run, standard library only
(no numpy or pandas). Data files are queried with DuckDB locked to reading inside `workspace/`.

Servers are configured in [`config/mcp_servers.yaml`](config/mcp_servers.yaml), and their risk
rules in [`config/policy.yaml`](config/policy.yaml). OAuth tokens are stored encrypted (Fernet)
in Postgres and refreshed automatically. A connected account is usable only by the user who
connected it.

## Uploads and pictures

Attach files with the paperclip, by dropping them on the chat, or paste a screenshot into the
message box (up to 25 MB each). Supported: PDF, pictures (JPEG, PNG, WebP, HEIC, GIF, BMP,
TIFF), Word (.docx), PowerPoint (.pptx), Excel (.xlsx) and text files (.txt, .md, .csv, .json,
.html, code). Old .doc/.ppt/.xls files need saving in the new format first.

- **Text recognition (OCR)** runs locally with [RapidOCR](https://github.com/RapidAI/RapidOCR)
  (PP-OCR models on ONNX Runtime, bundled; no download). It reads pictures and scanned PDF
  pages (up to 100 per PDF, `NEXUS_DOCUMENTS_OCR_MAX_PAGES`), about a second each. Its models
  read English and Chinese best.
- **The vision model** (`NEXUS_VISION_MODEL`, default `ollama:qwen3-vl:8b-instruct`) describes
  each picture when it is uploaded (about 20 s), so the description and the text found in the
  picture can be searched and are shown to the chat model with every message. For anything the
  description doesn't cover (counting, colours, small details) the agent calls
  `documents__ask_image`, which shows the picture to the vision model again with the question.
  This works with any chat model, including the text-only default.
- Pictures are kept (as JPEG, at most 2048 px) so they can be looked at again; other uploads
  keep only their text. Deleting the upload or the conversation deletes them.
- Without the vision model (empty `NEXUS_VISION_MODEL`, or not pulled), pictures still get
  their OCR text; a picture with no text is then refused with the reason. Any vision-capable
  model works, e.g. `google_genai:gemini-3.1-flash-lite` (pictures then go to Google).

## Choosing the model

Each conversation can use a different model: pick it in the chat header. New conversations
start with the model you picked last.

| | Local: `ollama:qwen3:8b` (default) | Gemini: `google_genai:gemini-3.1-flash-lite` |
|---|---|---|
| Cost | free | paid per use (about $0.002 per message here) |
| Privacy | everything stays on your machine | messages, tool results, email/Drive content and PDF passages go to Google |
| Speed | 10-40 s per reply on a laptop | a few seconds |
| Works offline | yes | no |

To enable Gemini, put an API key from [Google AI Studio](https://aistudio.google.com/apikey)
in `.env` as `GOOGLE_API_KEY` and restart. Until then it shows in the picker as unavailable,
with the reason.

```bash
NEXUS_LLM_PROVIDER=ollama          # the default: ollama | anthropic | openai | google_genai | openai_compatible
NEXUS_LLM_MODEL=qwen3:8b
NEXUS_LLM_ALTERNATIVES=["ollama:qwen3:8b","google_genai:gemini-3.1-flash-lite"]
```

Any provider can be the default or an alternative (Anthropic and OpenAI need their API keys).
Embeddings always come from `NEXUS_EMBEDDING_*` (local `nomic-embed-text` by default), and
memory extraction uses the default model, so with a local default they stay on your machine.
Compare models on the evaluation suite with `uv run nexus eval --model provider:model`.
The planner and self-check features are off by default because they didn't help `qwen3:8b`;
re-test them with a stronger model.

## Performance

On a local model, nearly all response time is the model reading the prompt and writing the
answer (tools take well under a second). The Activity dashboard shows the split for your runs
under **Where the time goes**, and hovering a turn's duration in **Conversations** shows it per
message. Nexus keeps the time down by:

- **Reusing Ollama's prompt cache.** Ollama keeps what it has read and reuses the longest
  unchanged start of the next prompt. Nexus orders the prompt for that: system prompt and tool
  definitions first (identical within a conversation), the running summary, the conversation,
  and per-message context (clock, memories, file passages) after the user's message.
- **A tool list that stays put.** Tool definitions sit at the very start of the prompt, so any
  change there makes the model read the whole conversation again. The list changes only when a
  message clearly needs a tool it lacks (small talk and follow-ups like "thanks!" or "and in
  London?" never change it), and new tools are appended.
- **Reading ahead while you read.** After each reply, Nexus has the local model read the
  conversation as your next message will send it, so that message only reads its own words.
  Summarizing older turns of a long chat also happens then, not while you wait. A new message
  cancels this work.
- **Showing only relevant tools**: of the best-matching tools, those that match the request
  clearly less well than the best one are left out, so the model reads a few tool definitions
  instead of dozens (a database question sees the 5 database tools, not 13 mixed ones).
- **A cap on reply length** (`NEXUS_OLLAMA_NUM_PREDICT`, 4096 tokens), so a model stuck
  repeating itself can't hold a conversation for minutes.
- **Keeping the model loaded** (`NEXUS_OLLAMA_KEEP_ALIVE_S`) and loading it at startup.
- **Memory extraction after the chat goes quiet**, so it never competes with your next message.

Measured on an M5 with 24 GB (qwen3:8b, the same 7-message conversation: time zones, small
talk, weather, a unit conversion, listing files): 77 s in total before, 37 s after; time spent
reading the prompt fell from 46 s to 11 s. Messages that keep their tools read in 0.1-0.5 s.
A message that switches topic and needs new tools still reads the conversation once (about
1 s per 1,000 tokens).

What you can do:

- **Give Ollama memory.** If macOS is swapping (`sysctl vm.swapusage`), everything slows down
  and gets erratic. Lower Docker Desktop's memory limit (Settings → Resources; this stack needs
  about 4 GB), stop Phoenix when you don't use it (`docker compose stop phoenix`), and close
  other apps that load models into Ollama.
- **Optional Ollama settings** (set them for the Ollama app, then restart it):
  `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` halve the conversation cache's
  memory with no noticeable quality loss.
- **Start a new chat for a new topic.** Every message carries the conversation so far; a long
  chat costs more on every turn even with the cache.
- **Try the MLX build of a model** on Apple Silicon (Ollama 0.40+): `qwen3.5:9b-mlx` read prompts
  about 35% faster than qwen3:8b here (630 vs 460 tokens/s) and caches them the same way, but
  took more steps per task (evals: 19/20 in 477 s against qwen3:8b's 20/20 in 453 s).
- A hosted model (Anthropic, OpenAI, …) answers in a few seconds regardless of your machine.

## Security model

- Sign-in with JWT; failed sign-ins are throttled per account and per client address.
- Users see only their own conversations, memories, documents, activity and connected accounts.
- Tool risk comes from MCP annotations plus policy overrides. Reads run automatically, writes
  ask, destructive actions and external communication always ask, and `deny` rules block a tool
  outright. Approvals survive restarts.
- Tool output and document text are treated as untrusted data in the prompt.
- Model-written Python runs in a separate sandboxed worker (Monty) with memory and time limits
  and no network; SQL over files can only read inside `workspace/`.
- Every tool call is written to an audit log, with secrets redacted from its arguments.
- Traces contain no prompt or tool content unless `NEXUS_OTEL_CAPTURE_CONTENT=true`.

## Observability and testing

- **Activity dashboard:** the pulse icon in the sidebar. See
  [docs/observability.md](docs/observability.md) for it and for traces (`make phoenix`).
- **Tests:** `make check` runs lint, types and unit tests; `make test-int` runs the integration
  tests against Postgres; `make e2e` runs browser end-to-end tests against the real stack.
- **Evaluations:** `uv run nexus eval` runs 20 real tasks (SQL, multi-step SQL to file and to
  note, time zones, browser, PDF, a receipt picture (OCR), counting shapes in a picture (vision
  model), web search, library docs, interest calculation, currency, weather, Wikipedia, paper
  lookup, YouTube, a CSV file, Python, git history) and checks each against ground truth.

## Layout

```
backend/src/nexus/    API (FastAPI), agent (LangGraph), MCP hub, memory, documents, security
mcp_servers/nexus_core/  our MCP servers: nexus-core, research, analysis
frontend/             React + TypeScript UI
config/               MCP servers and tool policy
infra/                Docker images, nginx, Postgres init, SearXNG
docs/                 account setup, observability
plan.md               design, decisions and progress log
```
