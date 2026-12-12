# How a message is answered (and where the time goes)

This page follows one message from the browser to the answer. For each step it gives the
file, what happens, how long it normally takes, and how to see its time. Read it top to
bottom when a reply is slow: the slow step is almost always one of the four in
[Common causes of a slow reply](#common-causes-of-a-slow-reply).

Typical times below are for this setup: qwen3:8b on Ollama on an Apple M5 with 24 GB
(reads a prompt at ~380 tokens/s, writes ~17 tokens/s when memory is free; about half that
when macOS is swapping), and Gemini 3.1 Flash Lite as the hosted model.

## The path at a glance

```
Browser (frontend/src/hooks/useThread.ts)
  │  POST /threads/{id}/messages            → opens an SSE stream of run events
  ▼
API (backend/src/nexus/api/thread_routes.py: _start)
  │  RunManager.start() cancels the after-turn work of the previous message
  ▼
Run (backend/src/nexus/agent/runs.py: _execute / _stream)
  │  records the run in the `runs` table, streams events to the browser
  ▼
LangGraph agent (backend/src/nexus/agent/graph.py)
  │
  ├─ 1. prepare ── documents search, memory recall, (planner: off by default)
  │
  ├─ 2. agent ──── choose tools → fit the conversation in the budget → call the model
  │        │
  │        ├─ the model calls tools ──→ 3. tools ── policy, approval, MCP call, audit
  │        │                                 │
  │        │                                 └──→ back to 2. agent (one more model call)
  │        │
  │        ├─ empty or unfinished reply ──→ nudge ──→ back to 2. agent
  │        ├─ step budget reached ──→ limit / give_up ──→ end
  │        └─ final answer ──→ end
  │
  ▼
After the reply (graph.py: after_turn, started by runs.py)
     summary of older turns if needed, then Ollama prewarm of the next prompt
     (cancelled as soon as the user sends the next message)
```

**Every round trip through `agent` is one model call.** A question that needs one tool is
two model calls (pick the tool, then answer); one that needs three tools in a row is four.
On the local model each call costs reading time plus writing time, so the number of model
calls is the first thing to look at.

## Step by step

### 0. Browser → API (≈ 0 s)

- `frontend/src/hooks/useThread.ts` posts the message and reads the event stream.
- `api/thread_routes.py` `_start()` checks the chosen model and calls `RunManager.start()`.
- `agent/runs.py` refuses a second run on the same conversation (409), cancels the
  previous message's after-turn work (step 5), and starts the graph.
- Events sent to the browser: `run_started`, `phase` (preparing / thinking / tools /
  checking / compacting: the status line under the message), `token`, `tool_call`,
  `tool_result`, `approval_required`, `run_finished`.

### 1. `prepare`: once per message (normally < 0.5 s)

`graph.py: prepare()`

| Work | When | Normal time | Slow when |
|---|---|---|---|
| Search attached documents (hybrid search, `documents/library.py`) | the conversation has ready documents | 0.1-0.5 s | the embedding model is loading |
| Recall memories (`memory/`) | memory enabled | 0.1-0.3 s | the embedding model is loading |
| Make a plan (`agent/planner.py`) | `NEXUS_AGENT_PLANNER` = auto/always (default off) | one extra model call | always: it is a whole model call |

The results become the "turn context", which is placed **after** the user's message (not
in the system prompt) so the prompt cache survives.

### 2. `agent`: one model call (the step that usually costs the most)

`graph.py: agent()` does four things in order:

**2a. Choose the tools** (`visible_tools()` → `agent/tool_selection.py: select()`),
normally < 0.3 s.
- With more than 20 tools in total, only the relevant ones are shown: keyword match plus
  embedding similarity (nomic-embed-text through Ollama), at most
  `NEXUS_TOOL_RETRIEVAL_TOP_K` (12) plus the core tools of each chosen server.
- **Sticky list:** the tools shown for the previous message are kept as they are unless the
  message clearly needs a tool that is missing; then new ones are *appended*. This is to
  keep the prompt cache (see 2d).
- The tool descriptions are embedded once, at startup (`tools_prepared` in the log, ~3 s).
  An embedding request that takes longer than 10 s is abandoned and keyword matching
  alone is used for 60 s (`tool_embeddings_unavailable` in the log).

**2b. Fit the conversation in the budget** (`agent/context.py: ContextWindow.prepare()`),
normally 0 s.
- When the conversation exceeds `NEXUS_CONTEXT_BUDGET_TOKENS` (6000), older turns are
  replaced by a running summary. Writing a summary is a model call (5-20 s locally).
- This is normally done in step 5, after the previous reply, so the message doesn't wait.
  A summary written here shows as `context_summarized` in the log during the run.

**2c. Build the prompt** (`compose()`), ≈ 0 s. Order, chosen for the prompt cache:
1. system prompt (`agent/prompts.py`, ~2.6k tokens, includes today's date) **plus the tool
   definitions** (qwen3's template puts them inside the system message)
2. the running summary, if any
3. the conversation
4. the turn context (documents, memories) after the user's message

**2d. Call the model.** Ollama: `llm/factory.py` ChatOllama; hosted: Gemini / OpenAI /
Anthropic.

Time for one local call = **reading the new part of the prompt + writing the reply**:

| Part | Speed (qwen3:8b, M5) | Example |
|---|---|---|
| Reading, prompt found in cache | only the new tokens | 0.1-0.7 s |
| Reading, cache miss | ~380 tokens/s (~200 when swapping) | 12k-token prompt: 30-60 s |
| Writing | ~17 tokens/s (~10 when swapping) | 150-word answer (~200 tokens): 12-20 s |
| Loading the model | only if it was unloaded | 2-10 s |

**The prompt cache.** Ollama reuses the longest unchanged *start* of the prompt. Because the
tool definitions sit at the very start, anything that changes them makes the model read the
**whole conversation again**:
- the message needs a tool that wasn't shown before (e.g. the first calendar question in a
  conversation adds the calendar tools: ~7k tokens);
- the conversation switches model (Gemini → qwen3: qwen3 has never read it);
- the system prompt changes (it includes the date: the first message after midnight);
- another conversation or the eval used Ollama in between (one cache slot).

Hosted models (Gemini): 1-3 s per call normally. A request with no response for 10 s
(`NEXUS_LLM_TIMEOUT_S`) is retried once. Ollama calls fail after 180 s without a response
(`NEXUS_OLLAMA_TIMEOUT_S`).

Then `route()` decides where to go:
- the reply has tool calls → `tools` (or `limit` once `NEXUS_AGENT_MAX_STEPS`, 15, is used)
- empty reply, or "I will now…" without doing it → `nudge` → `agent` again (one more call)
- still empty → `give_up`
- `NEXUS_AGENT_REFLECT` on and tools were used → `reflect` (one more call; default off)
- otherwise → end

### 3. `tools`: run the tool calls (usually 0.2-3 s)

`graph.py: tools()`
- Policy (`security/policy.py`, `config/policy.yaml`): read tools run, write/destructive
  ones may need approval → the run stops with `approval_required` and **waits for the user**
  (this time is not the agent's; the run record shows status `awaiting_approval`).
- All the calls of one model reply run **in parallel**. A write requested in the same reply
  as reads is held back (the model hasn't seen the read results yet) and costs one more
  model call.
- The call goes through `mcp/hub.py` to the MCP server (or in-process for documents and
  schedules). Some servers ask the user to confirm (Google Workspace elicitation →
  `ask_input` node), which also waits for the user.
- Results are cut to `NEXUS_TOOL_RESULT_MAX_CHARS_LOCAL` (8000 characters) for a local
  model, 30000 for hosted ones. **Every result is read by the next model call**: 8000
  characters ≈ 2k tokens ≈ 5 s of reading locally.
- Every call is written to the audit log with its duration (Activity page, and the tool
  rows under each message show "475 ms").
- Public read-only servers can cache results (`cache:` in `config/mcp_servers.yaml`).

Then back to **2. agent**: another model call that reads the tool results.

### 4. End of the run

`runs.py` sends `run_finished` and writes the run record: total time, model calls, time
in the model split into load / reading (`prompt_ms`) / writing (`gen_ms`), tokens, tool
calls. If the user pressed Stop, the partial answer is kept.

### 5. After the reply: work for the next message (background)

`graph.py: after_turn()`, started by `runs.py` after a completed or stopped run:
1. If the conversation is above 75% of the budget, write the summary now
   (`context_summarized`).
2. Local model only: send the next message's prompt to Ollama with a placeholder user
   message and a 1-token reply, so the next real message finds the whole conversation in
   the cache (`prompt_prewarmed ms=…` in the log).

The next message cancels this work. **If you send a message right after a reply**, it may
still have to read the conversation itself.

Memory extraction (`runtime.py: after_turn` → `MemoryWriter`) waits until the conversation
has been quiet for `NEXUS_MEMORY_WRITE_DELAY_S` (45 s) and runs only when no run is active,
so it doesn't compete with replies.

## Common causes of a slow reply

| Symptom | Likely cause | Check | Fix |
|---|---|---|---|
| Local reply: `prompt_ms` is most of the time | prompt cache miss (new tools, model switch, other use of Ollama) | log: `prompt_prewarmed`; run: input tokens vs `prompt_ms` | keep one model per conversation; start a new chat when switching |
| Local reply: `gen_ms` is most of the time | long answer, or several model calls | run: `output_tokens`, `llm_calls` | ask for a shorter answer; use Gemini for long ones |
| Everything local is ~2x slower than the table above | macOS swapping | `sysctl vm.swapusage`; Activity Monitor → Memory | close heavy apps, lower Docker's memory, unload the vision model (`ollama stop qwen3-vl:8b-instruct`) |
| Run time far above model time (`duration_ms` ≫ `llm_ms`) | tool calls, embedding wait, or approval wait | audit durations; log `tool_embeddings_unavailable` | see step 2a / step 3 |
| Hosted reply takes minutes | provider stall | `llm_ms` ≈ `duration_ms`, few tokens | timeout + retry (step 2d) |
| Many model calls for a simple question | the model calls tools one by one, or nudges | `llm_calls`, the tool rows under the message | tool descriptions in `config/mcp_servers.yaml` |

## How to measure a slow reply

**1. The run record** (one row per message). From the project folder:

```bash
uv run python - <<'EOF'
import asyncio, psycopg
from psycopg.rows import dict_row
from nexus.config import Settings
async def main():
    async with await psycopg.AsyncConnection.connect(Settings().database_url, row_factory=dict_row) as c:
        rows = await (await c.execute("""
            SELECT started_at, duration_ms, model, llm_calls, llm_ms, load_ms, prompt_ms, gen_ms,
                   input_tokens, output_tokens, tool_calls, status, left(input, 40) AS input
            FROM runs ORDER BY started_at DESC LIMIT 10""")).fetchall()
        for r in rows:
            print(r)
asyncio.run(main())
EOF
```

Read it as:
- `duration_ms` = total time; `llm_ms` = time in the model; the rest is tools, embedding
  and approval waits.
- `prompt_ms` = reading, `gen_ms` = writing, `load_ms` = loading the model (Ollama only;
  hosted models show 0).
- `input_tokens / (prompt_ms / 1000)` far below ~380 tokens/s means the cache was missed
  *and* the machine is slow (swap); a small `prompt_ms` with large `input_tokens` means the
  cache worked.
- `llm_calls` = number of trips through the `agent` step.

**2. The tool calls**: the rows under each message ("list events · calendar · 475 ms"), or
the Activity page.

**3. The API log** (`uv run nexus serve` output). Useful lines:

| Line | Means |
|---|---|
| `mcp_call tool=… ms=…` | one tool call and its time (`cached=True`: served from the result cache) |
| `tool_embeddings_unavailable` | embeddings failed or timed out: keyword-only matching for 60 s |
| `tools_prepared seconds=…` / `model_warm seconds=…` | startup preparation |
| `context_summarized` / `context_summary_reused` | a summary was written / reused |
| `prompt_prewarmed ms=… tools=… messages=…` | the next prompt was read ahead of time |
| `empty_reply_retry` | the model gave an empty reply and was asked again |

**4. Ollama itself**: `ollama ps` shows loaded models (two big models together means
memory pressure); the Ollama server log shows each request's prompt/eval timings.

**5. Raw model speed**, without Nexus: send the same prompt twice to Ollama and compare
`prompt_eval_duration` and `eval_duration` in the response (first = cold read, second =
cached).

## Settings that affect speed

| Setting | Default | Effect |
|---|---|---|
| `NEXUS_LLM_PROVIDER` / `NEXUS_LLM_MODEL` | ollama / qwen3:8b | the biggest factor; Gemini 3.1 Flash Lite answers in 2-6 s |
| `NEXUS_TOOL_RETRIEVAL_TOP_K` | 12 | tools shown per message (8 broke an eval task) |
| `NEXUS_CONTEXT_BUDGET_TOKENS` | 6000 | conversation tokens sent per call |
| `NEXUS_TOOL_RESULT_MAX_CHARS_LOCAL` | 8000 | characters of one tool result a local model reads |
| `NEXUS_OLLAMA_NUM_PREDICT` | 4096 | longest reply |
| `NEXUS_OLLAMA_KEEP_ALIVE_S` | 3600 | how long the model stays loaded |
| `NEXUS_LLM_TIMEOUT_S` | 10 | hosted models: wait before retrying |
| `NEXUS_OLLAMA_TIMEOUT_S` | 180 | Ollama: wait before failing |
| `NEXUS_AGENT_PLANNER` / `NEXUS_AGENT_REFLECT` | off / false | each adds a model call when on |
| `NEXUS_AGENT_MAX_STEPS` | 15 | most model calls in one message |
