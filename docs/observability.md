# Observability

Nexus has two layers. You need only the first.

## 1. Activity dashboard (built in, always on)

Open it from the pulse icon at the bottom of the sidebar. It reads from Postgres, so there is
nothing extra to run:

| Shows | Source |
|---|---|
| Runs, completion rate, response time (median / p95) | `runs` table: one row per agent run |
| Model calls, model time, tokens | `runs`, filled by a LangChain callback |
| Tool calls, errors and latency per server and tool | `audit_log`: one row per tool call |
| Approval decisions (automatic, approved, rejected, blocked by policy) | `audit_log` |
| Recent failures, with a link to the chat | `runs` + `audit_log` |
| Live MCP server state | MCP hub |

Admins see everyone's activity (or only their own, with "Only mine"); other users see only their
own. The API is `GET /metrics/overview?days=1|7|30[&mine=true]`.

Runs started from the web UI or API are recorded. CLI `chat` and `eval` runs are not.

## 2. OpenTelemetry traces (optional)

Each run becomes one trace:

```
agent.run (AGENT)            user, conversation (session.id), run kind, status
├─ llm agent (LLM)           model, provider, token counts
├─ tool postgres__execute_sql (TOOL)
│  └─ MCP send tools/call    (span from the MCP SDK)
├─ llm agent (LLM)
└─ llm reflect / summary ... helper calls, marked nexus.helper=true
```

Spans use OpenInference attribute names, so LLM-aware viewers display them natively. Any
OTLP/HTTP backend works: Phoenix, Jaeger, Grafana Tempo, Langfuse, and others.

**Local viewer (Arize Phoenix, open source):**

```bash
make phoenix                                            # http://localhost:6006
echo 'NEXUS_OTEL_ENDPOINT=http://localhost:6006/v1/traces' >> .env
make serve
```

The compose service is published on `127.0.0.1` only, with Phoenix authentication off. If you
expose it, set `PHOENIX_ENABLE_AUTH=true`, create an API key in Phoenix, and set
`NEXUS_OTEL_HEADERS=authorization=Bearer <key>`.

**Privacy:** by default, spans carry timings, names, token counts and errors, but no content.
`NEXUS_OTEL_CAPTURE_CONTENT=true` also attaches prompts, model output and tool arguments and
results. Once Gmail, Drive or Slack are connected, that includes email and document text, so turn
it on only while debugging, and only with a backend you control.
