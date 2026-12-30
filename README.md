<h1 align="center"><img src="docs/assets/hugo-banner.svg" alt="Hugo" width="100%"></h1>

<p align="center">
  <b>A self-hosted AI agent that works through <a href="https://modelcontextprotocol.io">MCP</a> servers.</b><br>
  Your mail, calendar, files and the web in one chat. It asks before it changes anything.
</p>

<p align="center">
  <a href="#quick-start-development"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white"></a>
  <a href="#how-it-works"><img alt="LangGraph agent" src="https://img.shields.io/badge/agent-LangGraph-1C3C3C?logo=langchain&logoColor=white"></a>
  <a href="#how-it-works"><img alt="React 19" src="https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white"></a>
  <a href="#choosing-the-model"><img alt="Local by default: Ollama" src="https://img.shields.io/badge/local_by_default-Ollama-111111?logo=ollama&logoColor=white"></a>
  <a href="#observability-and-testing"><img alt="32 eval tasks" src="https://img.shields.io/badge/evals-32_tasks-8250DF"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-2DA44E"></a>
</p>

<p align="center">
  <a href="#quick-start-development"><b>Quick start</b></a> ·
  <a href="#how-it-works"><b>How it works</b></a> ·
  <a href="#integrations"><b>Integrations</b></a> ·
  <a href="#security-model"><b>Security</b></a> ·
  <a href="#observability-and-testing"><b>Evals</b></a> ·
  <a href="#troubleshooting"><b>Help</b></a>
</p>

<p align="center">
  ⭐ <b>If you like Hugo, please <a href="https://github.com/nipin009/unviersal-mcp-Agent">star this repo</a>.</b> It helps other people find it.
</p>

<table>
<tr>
<td width="62%" valign="top">

https://github.com/user-attachments/assets/aa6bd34f-2916-49e2-b13a-df84781646ba

</td>
<td width="38%" valign="top">

**The demo in 2:21** (it starts muted: click the speaker for the narration)

Three quick questions first, then one real session:

1. Catch up on email
2. Check tomorrow's meetings
3. Schedule a meeting
4. Plan the day
5. Find a file in Drive
6. Read a scan and answer from it
7. Compare live flights
8. See the route
9. Turn a web page into a chart

</td>
</tr>
</table>

## What it does

<table>
<tr>
<td width="33%" valign="top"><b>Works in your apps</b><br>Gmail, Calendar, Drive, Notion and GitHub, once you connect them.</td>
<td width="33%" valign="top"><b>Finds things out</b><br>Web, Wikipedia, research papers, YouTube, weather, maps and flights.</td>
<td width="33%" valign="top"><b>Reads what you upload</b><br>PDFs, scans, photos, Word, PowerPoint and Excel, with the page cited.</td>
</tr>
<tr>
<td valign="top"><b>Makes things</b><br>Charts, diagrams, spreadsheets, and Word and PDF reports.</td>
<td valign="top"><b>Asks first</b><br>Changes wait for your approval, and every tool call is logged.</td>
<td valign="top"><b>Stays local</b><br>Runs on Ollama by default. Hosted models are one setting away.</td>
</tr>
</table>

<details>
<summary><b>All features in detail</b></summary>
<br>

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
- **Voice messages:** tap the microphone, speak and tap again: the request is sent. Answers are
  text only. Speech is recognized on your machine (Whisper), in English, Hindi and many other
  languages; recordings are not stored.
- **Profile:** change your name, photo and light or dark look (account menu → Edit profile).
- **Scheduled tasks and reminders:** "every weekday at 8, give me the top tech news" runs by
  itself, and so does "remind me tomorrow at 9 to call the bank"; each answer opens as a new,
  unread conversation (Schedules page, or just ask in the chat).
- **Chat controls:** stop a reply, regenerate the last answer, edit your last message, and
  search past conversations (titles, messages and answers).
- **Observability:** a built-in Activity dashboard, OpenTelemetry traces (optional Phoenix
  viewer), and an evaluation suite with weighted scores and history (Activity → Evals, admin only).

</details>

<details>
<summary><b>Contents</b></summary>
<br>

- [How it works](#how-it-works)
- [Quick start (development)](#quick-start-development)
- [Run everything in Docker](#run-everything-in-docker)
- [Public demo](#public-demo)
- [Using the app](#using-the-app)
- [Integrations](#integrations)
- [Uploads and pictures](#uploads-and-pictures)
- [Choosing the model](#choosing-the-model)
- [Performance](#performance)
- [Configuration](#configuration)
- [Commands](#commands)
- [Security model](#security-model)
- [Observability and testing](#observability-and-testing)
- [Troubleshooting](#troubleshooting)
- [Layout](#layout)

</details>

## How it works

```mermaid
flowchart LR
  ui["<b>Web app</b><br>chat, approvals"] <--> agent["<b>Agent</b><br>LangGraph"]
  agent <--> gate{"Policy<br>check"}
  gate -- "change<br>or send" --> ask["<b>You approve</b>"]
  gate <-- "read" --> mcp["<b>MCP servers</b><br>mail, files, web, maps, data"]
  ask --> mcp
  agent <--> llm["<b>Model</b><br>Ollama or hosted"]
  agent <--> db[("<b>Postgres</b><br>chats, memories")]
```

1. **Prepare.** Your message is matched against your long-term memories and the files
   attached to the conversation; the best passages go into the prompt, after your message.
2. **Pick tools.** Of all connected tools (over 250 with every account connected), a hybrid
   keyword + embedding search picks the few relevant ones. The model can ask for more with
   `find_tools`.
3. **Call the model**, which answers or asks for tool calls.
4. **Check each tool call** against the policy: reads run at once; writes, deletions and
   anything that sends a message stop at an approval card in the chat; denied tools are never
   offered. Every call is audited, then the model sees the result and continues (up to 15
   steps).
5. **After the reply**, long conversations are summarized and the local model reads the
   conversation ahead of your next message; facts worth remembering are saved once the chat
   goes quiet.

## Quick start (development)

Requirements: Python 3.12 (installed by uv), Docker Desktop, [uv](https://docs.astral.sh/uv/),
Node 22+, and [Ollama](https://ollama.com) 0.40 or later. A Mac with Apple Silicon and 16 GB of
memory runs the chat model; 24 GB or more leaves room for the vision model as well.
Pull these models:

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

Sign in with `NEXUS_ADMIN_EMAIL` / `NEXUS_ADMIN_PASSWORD`. Then try one of these:

<details>
<summary><b>Example requests</b></summary>
<br>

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

</details>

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

## Public demo

A setup anyone can try: visitors sign in with their Google account, chat runs on a hosted model
(no GPU needed), and only servers that are safe for strangers are connected. It runs on one
free VM, for example Oracle Cloud's Always Free ARM instance (2 cores, 12 GB
since June 2026), behind a free
Cloudflare Tunnel for HTTPS.

**The full server list works too.** Users who are not admins reach only the tools marked
`guest_tools` in `config/mcp_servers.yaml` (search, Wikipedia, maps, charts, the sample store,
weather ...). Mail, files, GitHub, notes, the browser and Python over the workspace stay the
admin's. Safest for a public server is still to leave them off it, as the demo list does.

**What is different in the demo list.** Integrations connect once per server and every
user shares them, so the demo leaves out everything tied to an account or to the host:
Notion, GitHub, the laptop, filesystem and git tools,
Playwright and searxng's `web_url_read` (they can open addresses inside the server's network;
`fetch_url` refuses those), and the shared notes and tasks.
[`config/mcp_servers.demo.yaml`](config/mcp_servers.demo.yaml) lists what stays: web search,
Wikipedia and papers, maps, charts and reports, Python, the sample store database, weather,
currency, time and library docs.
Gmail, Calendar, Drive, Tasks, Docs and Sheets are on it too: every visitor connects their own
account, once you have set up a Google client for several people
([docs/connect-accounts.md](docs/connect-accounts.md)).

**The short way.** With a server (Ubuntu, ports 80 and 443 open in the cloud console), a name
pointing at it (free from [DuckDNS](https://www.duckdns.org)) and the values of steps 1 and 2,
run `make deploy HOST=ubuntu@<server-ip> KEY=<ssh-key>` on your computer. It installs Docker,
asks for those values, generates all other secrets and starts everything with HTTPS. Run it
again to update; `.env` and the data on the server stay. Steps 3 to 5 are the manual way.

1. **Google sign-in.** In [Google Cloud Console](https://console.cloud.google.com/apis/credentials)
   create an OAuth client ("Web application") with the redirect URI
   `https://<your-host>/oauth/google/callback`, and publish the consent screen (Testing mode
   allows only listed test users).
2. **A Gemini key** from [AI Studio](https://aistudio.google.com/apikey). Check Google's
   current free-tier terms: limits are per key, shared by all visitors, and prompts on the free
   tier may be used by Google.
3. **On the server** (Docker installed), clone the repository and write `.env` from
   `.env.example`, with at least:

   ```bash
   NEXUS_SECRET_KEY=...            # python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
   NEXUS_JWT_SECRET=...            # python3 -c "import secrets; print(secrets.token_urlsafe(48))"
   POSTGRES_PASSWORD=...           # your own, letters and digits; set it before the first start
   SEARXNG_SECRET=...              # any random text
   NEXUS_ADMIN_EMAIL=you@gmail.com # your Google account becomes the admin
   NEXUS_ADMIN_PASSWORD=...        # 12+ characters (unused when password login is off)
   NEXUS_PUBLIC_URL_PROD=https://<your-host>
   NEXUS_GOOGLE_CLIENT_ID=...
   NEXUS_GOOGLE_CLIENT_SECRET=...
   NEXUS_GOOGLE_ALLOW_ANYONE=true  # any Google account; without it only the admin gets in
   NEXUS_PASSWORD_LOGIN=false
   GOOGLE_API_KEY=...
   NEXUS_LLM_PROVIDER=google_genai
   NEXUS_LLM_MODEL=gemini-3.1-flash-lite
   NEXUS_LLM_ALTERNATIVES=[]
   NEXUS_VISION_MODEL=google_genai:gemini-3.1-flash-lite
   NEXUS_OLLAMA_BASE_URL_DOCKER=http://ollama:11434   # embeddings only (nomic-embed-text)
   NEXUS_MCP_CONFIG_PATH=/app/config/mcp_servers.demo.yaml
   NEXUS_SCHEDULER_ENABLED=false
   NEXUS_SPEECH_MODEL=             # voice input is heavy for a small VM
   NEXUS_USER_DAILY_MESSAGES=10    # per person; you, the admin, have no limit
   NEXUS_GUESTS_DAILY_MESSAGES=200 # all of them together
   NEXUS_UPLOAD_RETENTION_HOURS=24
   ```

4. `make demo` builds and starts everything, including an Ollama container that serves only
   the small embedding model. The site listens on `127.0.0.1:8080`.
5. **HTTPS:** `cloudflared tunnel --url http://localhost:8080` gives a temporary
   `https://….trycloudflare.com` address (a named tunnel keeps a fixed one on your own
   domain). Use that address in `NEXUS_PUBLIC_URL_PROD` and in Google's redirect URI, then
   `make demo` again.

Admins (your account) have no limits and keep their uploads. Each user's conversations,
uploads, memories, charts and reports are their own. Others see how many questions they have
left under the message box.

## Using the app

The web app (`make web`, http://localhost:5173) has a sidebar with your conversations (grouped
by date, searchable) and five pages: **Integrations** (every MCP server, its sign-in, usage and
tools), **Schedules**, **Activity**, **Memory** and **Files** (every uploaded file stored in
the database: type, size, pages, indexed passages, the conversation it came from; search,
filter by type, delete). Drag the sidebar's edge to resize it; drag it far left, or press ⌘B, to
fold it to icons. In a new chat, pick an app on the thread to put an idea in the message box.

- **Chat.** Answers stream in; each tool the agent uses is a bead on the thread that leads to
  the answer (raspberry when it changed something); click it for arguments, result and timing, and a status line says what it is doing (getting ready, thinking, using
  a tool, checking the answer). Messages show when they were sent. Anything that
  changes data stops at an approval card in the conversation: approve, edit the arguments,
  allow the tool for the rest of the conversation, or reject with a reason.
- **Pictures and diagrams.** Ask for pictures ("show me photos of the Taj Mahal") and they appear
  under the answer; click one to enlarge it. Ask for a flowchart, mind map or other diagram and it
  is drawn in the chat, to open full size or download. Web pages an answer cites show their preview
  picture when the search found one. Your browser loads these pictures from the sites they are on. A picture the answer
  itself links to shows as a button first.
- **Inspector** (the panel button at the top right, or ⌘.): every tool call of the
  conversation with timing bars, the full arguments and results, and the attached files.
- **Model** for each conversation: the menu under the message box.
- **Theme:** Dark mode / Light mode in the sidebar; System is in the account menu below it.

<details>
<summary><b>Keyboard shortcuts</b></summary>
<br>

| Shortcut | Does |
|---|---|
| ⌘K / Ctrl+K | Command palette: conversations, pages, new chat, model, theme |
| ⇧⌘O | New chat |
| ⌘B | Collapse or expand the sidebar |
| ⌘. | Open or close the inspector |
| / | Search conversations |
| Enter / Shift+Enter | Send / new line |
| ↑ in an empty message box | Edit your last message |
| Esc | Stop the answer while it is being written |

</details>

On a phone the sidebar opens from the menu button at the top left.

## Integrations

| Server | Status | What you need |
|---|---|---|
| nexus-core (notes, tasks, time, calculator, unit and currency conversion, weather; our own MCP server) | works out of the box | — |
| research (Wikipedia, research papers, YouTube transcripts; ours) | works out of the box | optional `OPENALEX_API_KEY` |
| analysis (Python sandbox, SQL over CSV/Excel/Parquet/JSON files in `workspace/`; ours) | works out of the box | — |
| maps (places, nearby search, directions by car, bike or foot; OpenStreetMap; ours) | works out of the box | — |
| reports (charts, Excel spreadsheets, Word and PDF documents in `workspace/reports`; ours) | works out of the box | — |
| laptop (find and read your own files: Documents, Desktop, Downloads, Pictures, Movies, Music; create and edit text files, asking every time; ours) | works out of the box | optional `NEXUS_LAPTOP_DIRS` |
| Scheduled tasks (built in) | works out of the box | — |
| Git (official reference server; this repository by default) | works out of the box | optional `NEXUS_GIT_REPOSITORY` |
| Filesystem (sandboxed `workspace/` folder) | works out of the box | — |
| Web search (self-hosted SearXNG) | works out of the box | — |
| Firecrawl (backup when a search finds nothing or a page can't be read; those queries and addresses go to Firecrawl) | needs a key | optional `FIRECRAWL_API_KEY` (free: 1,000 credits a month, no card) |
| Browser (Playwright, headless and isolated) | works out of the box | — |
| PostgreSQL (read-only role, demo schema) | works out of the box | — |
| Context7 (library documentation) | works out of the box | optional `CONTEXT7_API_KEY` raises its rate limits |
| Documents (uploads: PDF, pictures, Word, PowerPoint, Excel, text) | built in | optional vision model (`ollama pull qwen3-vl:8b-instruct`) |
| Notion | needs sign-in | click **Connect account** on its Integrations page |
| GitHub | needs a token | `GITHUB_PERSONAL_ACCESS_TOKEN` (free) |
| Flights (Kiwi.com: fares, times, booking links; it only searches) | works out of the box | — |
| DeepWiki (how a public GitHub repository works) | works out of the box | — |
| Gmail, Calendar, Drive, Tasks, Docs, Sheets | need a Google OAuth client | see [docs/connect-accounts.md](docs/connect-accounts.md) (free) |

<details>
<summary><b>Where the free tools get their data</b></summary>
<br>

The free tools use public APIs that need no key: exchange rates from the European Central Bank
(frankfurter.dev), weather from Open-Meteo (MET Norway if it refuses), maps from OpenStreetMap (Nominatim for places,
FOSSGIS OSRM for
routes; driving times assume no traffic), Wikipedia, arXiv (with OpenAlex as a fallback when
arXiv is rate-limiting, which happens often since 2026) and YouTube captions. Python runs in
[Monty](https://github.com/pydantic/monty), Pydantic's sandboxed interpreter: no network, no
environment, read-only access to `workspace/`, 10 s and 256 MB per run, standard library only
(no numpy or pandas). Data files are queried with DuckDB locked to reading inside `workspace/`.

</details>

<details>
<summary><b>What the laptop tools can and can't touch</b></summary>
<br>

The laptop tools find your files by name (typos and partial words are fine), by contents
(macOS Spotlight) and by meaning (a local embedding index of your documents' first pages,
built in the background: about 10 minutes for 12,000 documents, then only changed files).
They can also create folders and text files, and edit part of a file. Each change waits for your approval, with
the path and the exact text on the card; "always allow" isn't offered. An edited file's old
version is kept in `data/laptop-backups`. They never delete, move or replace a whole file, and
don't edit Word, Excel or PDF files. Hidden files and folders (`.ssh`, `.env`, `.git`), `Library`,
dependency folders and files named like keys or credentials are never listed, read or changed;
Hugo's own folder is never changed. What they read is sent to the conversation's model, so with Gemini it leaves your computer.
On macOS the terminal running Hugo needs access to these folders (System Settings →
Privacy & Security → Files and Folders).

</details>

<details>
<summary><b>Reports, scheduled tasks and caching</b></summary>
<br>

Charts appear in the chat under the tool call, and spreadsheets and documents get a download
button. The reports tools only ever add files (a taken name gets a numbered suffix), so they
run without asking.

Scheduled tasks are set up on the Schedules page (in the sidebar) or by
asking in a chat; creating one from the chat asks for your approval. They repeat (daily,
weekdays, weekends or chosen days) or run once: "remind me tomorrow at 9 to ...", "in 20
minutes", "on Friday at 5 pm" (one-time tasks switch themselves off after running). Each run is
a new conversation titled with the task and time, marked unread (a dot in the sidebar, the
count in the tab title) until you open it, and works like a message you sent: a step that
needs approval waits there for you. Times use `NEXUS_AGENT_TIMEZONE`; a run missed while
Hugo was stopped happens once when it starts again.

Read-only lookups of public data (web search, page reads, Wikipedia, papers, maps, weather,
exchange rates, Context7) are cached for a while (`cache:` per server in the YAML), so asking
again is faster and the free APIs' rate limits are spared. Account data is never cached.

</details>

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
| Speed | 2-15 s per reply on a recent laptop (M5, 24 GB); longer for multi-step tasks | a few seconds |
| Works offline | yes | no |
| Evaluation suite (24 tasks) | 24/24, 580 s (median 19.5 s per task) | 24/24, 282 s (median 6.3 s per task) |

To enable Gemini, put an API key from [Google AI Studio](https://aistudio.google.com/apikey)
in `.env` as `GOOGLE_API_KEY` and restart. Until then it shows in the picker as unavailable,
with the reason. On the free tier, Google limits requests per minute: a burst of messages (or
the full evaluation suite at once) can fail with "429 RESOURCE_EXHAUSTED" until the minute
is over.

```bash
NEXUS_LLM_PROVIDER=ollama          # the default: ollama | anthropic | openai | google_genai | openai_compatible
NEXUS_LLM_MODEL=qwen3:8b
NEXUS_LLM_ALTERNATIVES=["ollama:qwen3:8b","google_genai:gemini-3.1-flash-lite"]
```

Any provider can be the default or an alternative (Anthropic and OpenAI need their API keys).
Embeddings always come from `NEXUS_EMBEDDING_*` (local `nomic-embed-text` by default), and
memory extraction uses the default model, so with a local default they stay on your machine.
Compare models on the evaluation suite with `uv run nexus eval --model provider:model` (these
runs are printed, not saved to the Evals page).
The planner and self-check features are off by default because they didn't help `qwen3:8b`;
re-test them with a stronger model.

## Performance

On a local model, nearly all response time is the model reading the prompt and writing the
answer (tools take well under a second). The Activity dashboard shows the split for your runs
under **Where the time goes**, and hovering a turn's duration in **Conversations** shows it per
message.

<details>
<summary><b>How Hugo keeps the time down</b></summary>
<br>

- **Reusing Ollama's prompt cache.** Ollama keeps what it has read and reuses the longest
  unchanged start of the next prompt. Hugo orders the prompt for that: system prompt and tool
  definitions first (identical within a conversation), the running summary, the conversation,
  and per-message context (clock, memories, file passages) after the user's message.
- **A tool list that stays put.** Tool definitions sit at the very start of the prompt, so any
  change there makes the model read the whole conversation again. The list changes only when a
  message clearly needs a tool it lacks (small talk and follow-ups like "thanks!" or "and in
  London?" never change it), and new tools are appended.
- **Reading ahead while you read.** After each reply, Hugo has the local model read the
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

</details>

Measured on an M5 with 24 GB (qwen3:8b, the same 7-message conversation: time zones, small
talk, weather, a unit conversion, listing files): 77 s in total before, 37 s after; time spent
reading the prompt fell from 46 s to 11 s. Messages that keep their tools read in 0.1-0.5 s.
A message that switches topic and needs new tools still reads the conversation once (about
1 s per 1,000 tokens).

<details>
<summary><b>What you can do to speed it up</b></summary>
<br>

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

</details>

## Configuration

Everything is set in `.env` (see [`.env.example`](.env.example), which explains each line).
Settings are named `NEXUS_` + the setting; the ones you are most likely to change:

| Setting | Default | What it does |
|---|---|---|
| `NEXUS_LLM_PROVIDER`, `NEXUS_LLM_MODEL` | `ollama`, `qwen3:8b` | the default chat model |
| `NEXUS_LLM_ALTERNATIVES` | qwen3:8b, Gemini Flash-Lite | models offered in the chat header |
| `NEXUS_PRIVATE_MODEL` | (off) | `provider:model` that takes over from a hosted model once a conversation has read your own data with a tool (mail, calendar, Drive, Notion, GitHub, laptop files, notes). Your messages and uploaded files still go to the hosted model |
| `NEXUS_LLM_FREE_PLAN` | `false` | the login page warns that the model's provider may learn from what people write (Gemini's free plan) |
| `NEXUS_VISION_MODEL` | `ollama:qwen3-vl:8b-instruct` | describes pictures; empty turns it off |
| `NEXUS_OCR_ENABLED` | `true` | text recognition in pictures and scanned PDFs |
| `NEXUS_SPEECH_MODEL` | `auto` | Whisper model for voice messages, downloaded on first use: `large-v3-turbo` (1.6 GB) on an Apple Silicon Mac's GPU, `small` (0.5 GB) in Docker and elsewhere; empty turns the microphone off |
| `NEXUS_SPEECH_LANGUAGE` | — | language spoken, e.g. `en` or `hi`; empty = detected in each recording |
| `NEXUS_CONTEXT_BUDGET_TOKENS` | `6000` | conversation sent per call; older turns are summarized |
| `NEXUS_OLLAMA_KEEP_ALIVE_S` | `3600` | how long Ollama keeps the chat model loaded |
| `NEXUS_OLLAMA_NUM_PREDICT` | `4096` | most tokens one reply may generate |
| `NEXUS_OLLAMA_TIMEOUT_S` | `180` | seconds without any response from Ollama before a call fails |
| `NEXUS_LLM_TIMEOUT_S` | `10` | hosted models (Gemini, OpenAI, Anthropic): seconds without a response before the request is retried once |
| `NEXUS_LLM_SPARE_AFTER_S` | `1.5` | Gemini: seconds without the first word before a spare request is sent (at most two; the first to answer is used, the rest are cancelled). A hung request then costs a moment instead of 3–12 s, for a little more quota; no spares are sent in a busy minute (10 requests; Google's free plan allows 15) or after a rate limit; `0` = never |
| `NEXUS_TOOL_RESULT_MAX_CHARS_LOCAL` | `8000` | how much of one tool result a local model reads (hosted models: `NEXUS_TOOL_RESULT_MAX_CHARS`, 30000) |
| `NEXUS_LAPTOP_DIRS` | Documents, Desktop, Downloads, Pictures, Movies, Music | folders the laptop tools may search, read and, with your approval, write in (comma-separated) |
| `NEXUS_AGENT_TIMEZONE` | `UTC` | the clock and calendar time zone of the agent |
| `NEXUS_AGENT_MAX_STEPS` | `15` | model calls per message |
| `NEXUS_MEMORY_ENABLED` | `true` | long-term memory |
| `NEXUS_DOCUMENTS_MAX_MB` | `25` | largest upload |
| `NEXUS_DOCUMENTS_MAX_PAGES` | `500` | longest PDF accepted (pages) |
| `NEXUS_SCHEDULER_ENABLED` | `true` | scheduled tasks (checked every `NEXUS_SCHEDULER_INTERVAL_S`, 30 s) |
| `NEXUS_AGENT_PLANNER`, `NEXUS_AGENT_REFLECT` | `off`, `false` | planning and self-check steps |
| `NEXUS_AGENT_GROUND_ANSWERS` | `true` | answers about the world must come from a lookup tool, not the model's memory |
| `NEXUS_AGENT_UNDERSTAND` | `true` | work out what each message means first: follow-ups, abbreviations, facts to look up, when to ask |
| `NEXUS_GOOGLE_CLIENT_ID`, `NEXUS_GOOGLE_CLIENT_SECRET` | — | Sign in with Google (see [Public demo](#public-demo)) |
| `NEXUS_GOOGLE_ALLOWED_EMAILS`, `NEXUS_GOOGLE_ALLOWED_DOMAINS` | `[]`, `[]` | who may sign in with Google besides `NEXUS_ADMIN_EMAIL`; both empty = only the admin |
| `NEXUS_GOOGLE_ALLOW_ANYONE` | `false` | let any Google account sign in; they get only `guest_tools` and the daily limits (production refuses it without a daily limit) |
| `NEXUS_VISITORS` | `false` | let people start without signing in: each browser is its own non-admin user (production refuses it without daily limits) |
| `NEXUS_MAX_ACTIVE_RUNS`, `NEXUS_LLM_REQUESTS_PER_MINUTE` | `0` | answers worked on at once, and Gemini requests a minute; more wait (0 = no limit) |
| `NEXUS_PASSWORD_LOGIN` | `true` | the email + password sign-in form |
| `NEXUS_USER_DAILY_MESSAGES` | `10` | questions a non-admin may ask per day, retries and scheduled tasks included (0 = unlimited; admins always are) |
| `NEXUS_ADMIN_SEES_PRIVATE` | `true` | Activity shows the admin other users' answers and tool results from their linked accounts and uploads |
| `NEXUS_USER_DAILY_UPLOADS`, `NEXUS_USER_DAILY_VOICE` | `10`, `30` | a non-admin's file uploads and voice messages per day (0 = unlimited) |
| `NEXUS_GUESTS_DAILY_MESSAGES` | `0` | questions all non-admins together may ask per day (0 = no such limit) |
| `NEXUS_UPLOAD_RETENTION_HOURS` | `0` | non-admins' uploads are deleted after this many hours (0 = kept) |
| `NEXUS_MCP_CONFIG_PATH` | `config/mcp_servers.yaml` | the server list (`config/mcp_servers.demo.yaml` for a public demo) |
| `NEXUS_OTEL_ENDPOINT` | — | send traces to Phoenix or another OpenTelemetry collector |

Secrets (`NEXUS_SECRET_KEY`, `NEXUS_JWT_SECRET`, the admin password, API keys and tokens) live
only in `.env`, which git ignores. MCP servers are added or changed in
[`config/mcp_servers.yaml`](config/mcp_servers.yaml), tool risk rules in
[`config/policy.yaml`](config/policy.yaml).

## Commands

| Command | What it does |
|---|---|
| `make sync` | install Python and frontend dependencies |
| `make up` / `make down` | start / stop Postgres and SearXNG |
| `make seed` | re-apply database roles and the demo store to a running stack |
| `make serve` | API on http://localhost:8000, reloading on code changes |
| `make web` | UI dev server on http://localhost:5173 |
| `make prod` / `make prod-down` | the whole app in Docker on http://localhost:8080 |
| `make logs` | follow the Docker services' logs |
| `make phoenix` | optional trace viewer on http://localhost:6006 |
| `make check` | lint, type check and unit tests |
| `make test-int` | integration tests (needs `make up`) |
| `make e2e` | browser end-to-end tests against the real stack |
| `make fmt` | format and auto-fix the Python code |
| `uv run nexus eval` | the evaluation suite (`--model`, `--only`, `--repeat`, `--json`) |
| `uv run nexus eval --selection` | tool selection only, in seconds: is each task's server shown to the model |

## Security model

- Sign-in with JWT; failed sign-ins are throttled per account and per client address.
- Users see only their own conversations, memories, documents, report files, activity and
  connected accounts. Everyone signs in to Google apps with their own account.
- **What the admin sees of others:** in Activity, their questions, the answers and the start of
  what each tool returned (2,000 characters), including from their mail, calendar, files and
  uploads. The admin can't use their accounts, open their conversations or ask Hugo about their
  data. The login page says so, and people agree before they link an account.
  `NEXUS_ADMIN_SEES_PRIVATE=false` hides everything that comes from linked accounts and uploads.
- Every tool is for admins only unless `guest_tools` in the server list says otherwise. Other
  users don't see the rest, nor the servers' errors, and can't call them by name.
- Daily limits for non-admins are counted in one database step, so messages sent at the same
  moment can't slip past them.
- **Prompt injection** (hidden instructions in a mail, file or web page) can't be ruled out with
  any language model, so the damage is limited: sending, changing and deleting need your
  approval; once a conversation holds private data, so does opening an address that neither you
  nor a public source gave exactly; pictures an answer links to load only when clicked. Read
  approval cards before you accept them.
- Tool risk comes from MCP annotations plus policy overrides. Reads run automatically, writes
  ask, destructive actions and external communication always ask, and `deny` rules block a tool
  outright. Approvals survive restarts.
- Tool output and document text are treated as untrusted data in the prompt.
- `fetch_url` refuses private and internal addresses, checked on every redirect, and connects
  to the address it checked (no second DNS lookup, so DNS rebinding can't reach the network
  inside).
- Model-written Python runs in a separate sandboxed worker (Monty) with memory and time limits
  and no network; SQL over files can only read inside `workspace/`.
- Every tool call is written to an audit log, with secrets redacted from its arguments.
- In production the API refuses to start with weak or missing secrets, plain HTTP, or open
  sign-in without a daily limit. The site sends a strict Content-Security-Policy, and Postgres
  and SearXNG listen on the computer itself only.
- Traces contain no prompt or tool content unless `NEXUS_OTEL_CAPTURE_CONTENT=true`.

## Observability and testing

- **Activity dashboard:** Activity in the sidebar. See
  [docs/observability.md](docs/observability.md) for it and for traces (`make phoenix`).
- **Tests:** `make check` runs lint, types and unit tests; `make test-int` runs the integration
  tests against Postgres; `make e2e` runs browser end-to-end tests against the real stack.
- **Evaluations:** `uv run nexus eval` runs 32 real tasks (SQL, multi-step SQL to file and to
  note, time zones, browser, PDF, a receipt picture (OCR), counting shapes in a picture (vision
  model), web search, library docs, interest calculation, currency, weather, Wikipedia, paper
  lookup, YouTube, directions, a CSV file, a chart, a schedule, a reminder, Python, git
  history, a bare question ("pm of india"), a false premise ("pm of us"), a follow-up in
  a conversation, a vague request that must be asked about, not done, and "weather tomorrow"
  with no place) and checks each against ground truth. `uv run nexus eval --selection` checks only
  which tools each task's first model call would be shown (about 15 s, no model calls): run it
  after changing tool descriptions or selection, before the full suite.
- **Eval scores:** the admin finds them in Activity → Evals, and can run or stop the evals there.
  Runs on that page always use the local Ollama `qwen3:8b`, whatever model the chat uses. The page has
  a card for each metric, scores over time, a task-by-metric table, where each task's time goes, what
  changed since the run before, and the setup of each run. A full run passes with an overall score of
  90% and every metric at its minimum. The weights and minimums are in
  `backend/src/nexus/eval_score.py`:

  | Metric | Weight | Required | What it measures |
  |---|---|---|---|
  | Correctness | 30% | 95% | the answer, file, note or schedule matches the true result |
  | Groundedness* | 10% | 85% | the answer says only what the tool results support |
  | Relevance* | 10% | 85% | the answer is about what was asked |
  | Completeness* | 5% | 85% | every part of the request is answered or done |
  | Tone* | 5% | 90% | polite, professional and clear |
  | Understanding | 10% | 80% | it asks when a request is unclear, corrects false premises, follows up |
  | Tool choice | 10% | 95% | the agent called the kinds of tool the task needs |
  | Tool retrieval | 5% | 95% | the agent was offered the kinds of tool the task needs |
  | Tool reliability | 5% | 90% | share of tool calls without an error |
  | Speed | 10% | 70% | full marks up to 20 s per task, none from 90 s |

  \* Judged by `qwen3:8b` itself, the model being tested: a good hint, not proof. On hand-labelled
  answers it was right 20 of 21 times for groundedness and 20 of 23 for each of the others. On the
  real tasks the completeness judge does worse: it often marks correct answers down.

## Troubleshooting

Open the problem you have.

<details>
<summary>No microphone button</summary>
<br>

Browsers allow the microphone only on `https://` and `localhost`.
It is also hidden when `NEXUS_SPEECH_MODEL` is empty. The first voice message waits for the
model to download.

</details>

<details>
<summary>Voice messages come out in the wrong language</summary>
<br>

Set `NEXUS_SPEECH_LANGUAGE` (e.g. `en`).

</details>

<details>
<summary>"Ollama isn't reachable" or "model not found"</summary>
<br>

Start the Ollama app and pull the models
listed in the quick start. In Docker, Ollama must run on the host.

</details>

<details>
<summary>Pictures get only their text, no description</summary>
<br>

The vision model isn't pulled
(`ollama pull qwen3-vl:8b-instruct`); the upload's tooltip says so.

</details>

<details>
<summary>Replies are slow or erratic</summary>
<br>

Check for swapping (`sysctl vm.swapusage`) and see
[Performance](#performance). The Activity dashboard shows where the time went.

</details>

<details>
<summary>Gmail, Calendar or Drive return nothing about other people</summary>
<br>

Google asks for your
permission first: answer the card in the chat (Allow once / Always allow).

</details>

<details>
<summary>A Notion or Google server shows "needs sign-in"</summary>
<br>

Click **Connect account** on its Integrations page;
see [docs/connect-accounts.md](docs/connect-accounts.md).

</details>

<details>
<summary>Paper search is slow</summary>
<br>

arXiv often refuses automated queries; Hugo then uses OpenAlex
for 5 minutes, without anything to do on your side.

</details>

<details>
<summary><code>make prod</code> refuses to start</summary>
<br>

Production mode checks its settings at startup and names
the unsafe one (short admin password, wildcard CORS, a non-HTTPS public URL, content capture
in traces).

</details>

## Layout

```
backend/src/nexus/    API (FastAPI), agent (LangGraph), MCP hub, memory, documents, security
mcp_servers/nexus_core/  our MCP servers: nexus-core, research, analysis, maps, reports, laptop
frontend/             React + TypeScript UI
config/               MCP servers and tool policy
infra/                Docker images, nginx, Postgres init, SearXNG
docs/                 account setup, observability
plan.md               design, decisions and progress log
CLAUDE.md             notes for AI coding assistants: commands, architecture, rules
```

⭐ **Like it? [Star this repo](https://github.com/nipin009/unviersal-mcp-Agent)**, and open an
[issue](https://github.com/nipin009/unviersal-mcp-Agent/issues) if something doesn't work.

<p align="right"><a href="#top">Back to top</a></p>
