# UI plan: Nexus as a premium AI workspace

Status: implemented (phases 1–7, 2026-12-11; see plan.md progress log). Frontend only, unless marked *optional backend*; every screen
uses the existing API (`frontend/src/api/client.ts`); no mock data.

## 1. What exists today

**Stack.** React 19, Vite 8, Tailwind 4, TypeScript 7, `lucide-react`, `react-markdown` +
`remark-gfm`. No router, no state library: `App.tsx` holds threads, tools and models;
`useThread` holds one conversation; every other panel fetches its own data. API under `/api`
(Vite proxy), bearer token in localStorage, chat over SSE (`POST` + streamed events).

**Run events** (`agent/runs.py`): `run_started`, `token`, `tool_call {id, name, args, server,
risk}`, `tool_result {status, content, truncated}`, `message`, `approval_required`, `error`,
`done {completed | awaiting_approval | error | cancelled}`. After a run the thread is reloaded
from `GET /threads/{id}` (source of truth). Runs survive disconnects; a running thread opened
elsewhere is polled every 2 s.

**Features to keep:**
- chat: streaming, stop, regenerate, edit last message, model per conversation (local or hosted)
- tool cards: arguments and result, risk badge, chart preview and download (reports)
- approvals: approve, always allow here, edit arguments, reject with reason, and MCP
  elicitation forms (Google confirmations)
- attachments: drag, paste and picker; indexing progress; image thumbnails
- sidebar: server-side search, rename, delete, unread dots for scheduled results
- MCP servers drawer: state, OAuth connect/disconnect (popup + `postMessage`), restart,
  tools per server
- Activity dashboard (metrics, time breakdown, conversation turns), Schedules, Memory, Login

**Weak points found while reading:**
- Always scrolls to the bottom on every token, even if the user scrolled up to read.
- The composer textarea doesn't grow with its text (fixed `rows=1`).
- Inter and JetBrains Mono are named in CSS but never loaded: system fonts render.
- Dark mode follows the OS only; there is no toggle.
- No code highlighting, no copy button on code or answers.
- Tool calls are separate heavy cards. There is no feeling of "the agent is working
  through steps", and no durations.
- The approval panel sits above the composer, away from the step it is about.
- Panels are right-side drawers of different widths. Integrations, the main selling point,
  are hidden behind a "Servers" button.
- Native `confirm()` dialogs; errors are plain red boxes; no toasts; no skeletons.
- Below about 900 px the fixed 256 px sidebar squeezes the chat; there is no mobile layout.

## 2. Design direction

Linear's restraint, Claude/ChatGPT's reading comfort, Cursor's visible agent work,
Raycast's integration list.

- **Calm surfaces, one accent.** Near-neutral greys (slightly cool), hairline borders,
  layered surfaces instead of shadows. One accent (refined indigo-violet) is used only for
  focus, primary actions and live activity. Status colors (green, amber, red, sky) appear
  only for meaning.
- **Typography.** Inter Variable for the UI (13–14 px chrome, 15.5 px reading text,
  1.65 line height) and JetBrains Mono for code, arguments and tool names. Both are
  self-hosted with `@fontsource-variable`: no font CDN, which fits a self-hosted app.
- **Dark first, light equal.** Theme setting: System / Light / Dark, stored locally,
  implemented with a `data-theme` attribute and CSS variables.
- **Motion with purpose.** 120–200 ms ease-out on enter, shared easing tokens. A shimmer
  only on live work, and no decorative loops. All of it is turned off by
  `prefers-reduced-motion`.
- **Density.** Comfortable in chat, compact in lists (Integrations, Activity).

### Design tokens (`index.css`, Tailwind 4 `@theme`)

| Group | Tokens |
|---|---|
| Surfaces | `--bg` (app), `--surface-1` (sidebar, cards), `--surface-2` (raised, hover), `--surface-3` (pressed, inputs), `--overlay` |
| Lines | `--border`, `--border-strong`, `--ring` |
| Text | `--fg`, `--fg-muted`, `--fg-subtle`, `--fg-on-accent` |
| Accent | `--accent`, `--accent-hover`, `--accent-soft` (tinted bg), `--accent-fg` |
| Status | `--ok`, `--warn`, `--danger`, `--info` + `-soft` variants |
| Risk | read = ok, write = warn, destructive = danger, external_comm = violet |
| Radius | 6 / 8 / 12 / 16 / full |
| Motion | `--ease-out`, `--dur-fast` 120 ms, `--dur` 180 ms, `--dur-slow` 260 ms |

Components read tokens only (`bg-surface-1`, `text-fg-muted`), so a theme or brand change is
one file.

## 3. Layout

```
┌────────────┬──────────────────────────────────────┬──────────────┐
│ Sidebar    │ Header: title · model · run status   │ Inspector    │
│ ⌘K search  ├──────────────────────────────────────┤ (toggle ⌘.)  │
│ New chat   │                                      │ Run steps    │
│ Today      │   Messages (max 760 px, centered)    │ timeline,    │
│  · chat    │                                      │ args/results │
│ Yesterday  │                                      │ of selected  │
│  · chat    │                                      │ step, files  │
│ …          ├──────────────────────────────────────┤ used         │
│ ─────────  │ Composer (attachments, model, send)  │              │
│ Integr. ●3 │                                      │              │
│ Schedules  │                                      │              │
│ Activity   │                                      │              │
│ Memory     │                                      │              │
│ user ▾     │                                      │              │
└────────────┴──────────────────────────────────────┴──────────────┘
```

- **Views** (hash routes, no router library): `#/c/{id}` chat, `#/integrations`,
  `#/activity`, `#/schedules`, `#/memory`. Old `#{threadId}` links still open their
  conversation.
- Integrations, Activity, Schedules and Memory become full views in the main area instead of
  drawers of different widths. Memory and Schedules can also open as a sheet from chat.
- **Responsive.**
  - Below 1024 px the inspector becomes an overlay sheet.
  - Below 768 px the sidebar becomes a drawer (swipe or menu button) and the composer is
    pinned with safe-area padding.
  - Touch targets are 40 px or more.

## 4. Screens

### 4.1 Chat

**Messages.**
- User messages are soft bubbles (`surface-2`, right-aligned, max 80 %), not saturated
  indigo.
- Assistant answers are full-width prose with no bubble, and a small Nexus mark on the first
  block of a turn.
- Hover actions: copy answer, regenerate (last answer), edit (last user message). These are
  the existing handlers.

**Markdown.**
- Code blocks have a header with the language and a copy button, and syntax highlighting
  (Shiki with a small language set, loaded lazily so the first paint stays fast).
- Tables scroll horizontally inside a bordered frame.
- Inline code is tinted, and blockquotes and lists are styled.
- Links open in a new tab and show their domain.

**Streaming.**
- A soft blinking caret at the end of the draft.
- The markdown of the draft is rendered with a `requestAnimationFrame` batch, so a fast
  token stream doesn't re-render more than about 60 times a second.
- **Scroll:** auto-follow only while the user is within about 80 px of the bottom.
  Otherwise a "↓ New messages" pill appears.

**Live status line** (replaces "Working…"). It is derived from events only:
- *Thinking…* after `run_started` or a `tool_result`
- *Using {tool title} · {server}* while a `tool_call` has no result
- *Waiting for your approval*
- *Writing…* while tokens arrive

Reasoning text is never shown. `qwen3` runs with `/no_think`, and hosted models' text is only
the answer.

**Run steps (Cursor-style).**
- The tool calls of one assistant turn are grouped into a collapsible block: "Used 3 tools ·
  4.2 s". While the run is live it is open; when the run is done it collapses to that
  one-line summary.
- **Each step row:**
  - server tile (monogram, deterministic hue)
  - human-readable title (`ToolInfo.title` or "search threads")
  - argument summary (the most telling argument: query, url, path, …)
  - status (spinner, check, error, waiting)
  - duration, measured on the client between `tool_call` and `tool_result` for live runs
- Clicking a row opens it in the inspector, or expands it inline on narrow screens.
- **Results:**
  - Pretty-printed JSON when the content parses, plain text otherwise.
  - "truncated" shown as a note.
  - Errors in a red callout with the server's message.
- Report files stay inline: a chart image card with a download button, or a file chip for
  xlsx, docx and pdf.

**Approvals inline.** The approval card appears in the stream right where the paused step
is.
- **Header color by risk:** amber for write, red for destructive, violet for sending
  externally.
- **Body:**
  - The arguments as a readable key/value list, with a "Raw JSON" toggle and an editor for
    Edit.
  - The server's reason.
- **Buttons:** Approve (⏎), Always allow here, Edit, Reject (Esc), with an optional reason.
  Several requests get per-item decisions plus Submit, as today.
- MCP elicitation keeps its current behaviour (choice buttons, URL mode, generic form),
  restyled.
- The composer shows "Answer the approval above" and stays disabled, as today.

**Composer.**
- Auto-growing textarea (up to about 40 % of the viewport).
- Attachment chips inside the composer, with progress for indexing ("Reading…",
  "Looking at the picture…").
- A footer row inside the composer:
  - left: attach (📎), the model picker as a compact menu (local "free" badge, unavailable
    models disabled with their reason), and the number of tools available ("214 tools ·
    13 servers", which opens Integrations)
  - right: Send / Stop
- A drop zone overlay over the whole chat while dragging.
- Shortcuts: ⏎ send, ⇧⏎ newline, Esc stop (while running), ↑ edit the last message (when the
  box is empty).

**Empty state.**
- "Good evening, {display_name}" and one line about what Nexus can do.
- Suggestion cards built from the servers that are actually connected (a fixed map from
  server name to 1–2 prompts: Gmail → "Summarize my unread emails", Calendar → "What's on my
  calendar tomorrow?", maps → "Coffee shops near …", research → …). Only connected servers
  produce cards, with the server tile on each card.
- A small strip of connected-integration tiles (links to Integrations).

**Header.**
- Conversation title (rename inline).
- Run state pill (Running / Waiting for approval / Error).
- Inspector toggle.
- Overflow menu: rename, delete, memory.

### 4.2 Inspector (right panel)

For the open conversation:
- the timeline of the current or last run (steps with timing bars relative to the run)
- the selected step's full arguments and result (copy buttons)
- files attached to the conversation

All of this comes from the same data as the messages (no new API). It is hidden by default
on narrow screens and remembered per user.

### 4.3 Integrations (Raycast-style)

**Layout.**
- Top: a search field ("Search integrations and tools…", filters both), status filter chips
  (All · Connected · Needs sign-in · Problems), and a summary ("13 of 16 connected · 226
  tools").
- Left list grouped by state, with the server tile, name, one-line description, status
  dot + label, and tool count. Keyboard ↑↓ ⏎.
- Right detail pane, described below.

**Detail pane.**
- Header: tile, name, transport badge (local process / remote HTTP / built-in), auth badge
  (none / token / OAuth).
- Status block:
  - connected: protocol version
  - needs sign-in: a Connect button (admin) or "Ask an admin" (non-admin)
  - failed: the error in a callout, with Reconnect
  - OAuth: signed in since, scopes as chips, auto-refresh, and Disconnect behind a
    confirmation dialog
- Usage, last 7 days, from `GET /metrics/overview` `servers[]`: calls, errors, p50 / p95
  latency (real data; hidden when there are no calls).
- Tools: a searchable list with the title, mono name, risk badge, approval mode ("asks
  first", "always asks", "blocked") and description; it expands for the full text.

The OAuth popup flow, `postMessage` refresh and restart stay exactly as they are; only the
presentation changes. A state change (connecting → connected) animates the status dot.

### 4.4 Sidebar and command palette

**Sidebar.**
- Conversations grouped by `updated_at`: Today, Yesterday, Previous 7 days, Previous 30
  days, Older.
- Unread dot and bold title.
- A running indicator on the conversation whose run is live in this tab.
- Inline rename (double-click or menu).
- Delete through a confirmation dialog.
- Search keeps the server-side `?q=` and highlights the matching words in titles.
- Skeleton rows while loading.
- Collapsible (⌘B) to an icon rail.

**Footer.**
- Nav items: Integrations (with a dot when something needs sign-in or failed), Schedules,
  Activity, Memory.
- User menu: theme, sign out.

**⌘K palette** (`cmdk`):
- new chat, conversation search (server-side), go to view, switch model for this
  conversation, toggle theme, connect an integration that needs sign-in

### 4.5 Activity, Schedules, Memory, Login

- **Activity:** same data and sections.
  - Restyled as a dashboard: stat tiles with deltas omitted (no fake trends), the timeline
    chart, time breakdown, server reliability table, approvals, failures, and the
    Conversations tab.
  - Charts keep the validated palette in `TimeBreakdown.tsx`.
- **Schedules:**
  - a card list (title, "Weekdays at 08:00 · Europe/…", next run, last status, open last
    result)
  - a "New scheduled task" dialog using the current fields
  - Run now, pause and delete use the existing endpoints
- **Memory:** a list with inline edit, kind badge and date; add with ⏎; delete with undo
  through a toast (the delete is sent after 5 s, or right away on navigation).
- **Login:** a centered card on a quiet gradient and grid background, the Nexus mark, and
  inline errors. The same `useAuth` flow.

### 4.6 States and edge cases

| Situation | Treatment |
|---|---|
| Loading a conversation | Message skeleton (2–3 blocks), not a spinner |
| Sidebar / lists loading | Skeleton rows |
| API unreachable | Top banner "Can't reach the Nexus server, retrying…" (probe `/health/live`), auto-hides |
| Stream error | Inline error after the last message with **Retry** (uses `retry(null)`) |
| Run cancelled | "Stopped" marker under the partial answer |
| Tool error | Red step row; the callout shows the server message |
| Tool interrupted (no result, not live) | Grey "not finished" row (today it is shown as an error) |
| Server needs sign-in | Amber dot in the sidebar nav; card in Integrations; empty-state suggestions skip it |
| No conversations | Friendly empty sidebar + "Start your first chat" |
| No search results | "No conversations match '…'" with clear button |
| Upload rejected | Toast with the reason; the chip shows the error state |
| Model unavailable | Disabled in the picker with the reason (existing `reason`) |
| Long content | Code and tables scroll; very long tool results are collapsed after 30 lines |
| 401 | Back to login (existing handler), toast "Signed out" |

### 4.7 Accessibility

- Radix primitives for dialog, menu, tooltip, popover and toast: focus trap, Esc, ARIA.
- Visible focus rings on every control; contrast AA in both themes.
- An `aria-live="polite"` region for the status line ("Using web search…") and a finished
  answer.
- Full keyboard use: palette, lists, approvals.

## 5. Implementation

### Dependencies

Small and mainstream; all are frontend dev-time or bundle dependencies:
- `@fontsource-variable/inter`, `@fontsource-variable/jetbrains-mono`: fonts, self-hosted
- `@radix-ui/react-dialog`, `-dropdown-menu`, `-tooltip`, `-popover`, `-toast`: accessible
  primitives
- `cmdk`: command palette
- `shiki`: code highlighting, with fine-grained bundles and a lazy import

No state library and no router: existing hooks plus a small `useHashRoute`.

### File structure (new and changed)

```
src/
  styles/tokens.css            design tokens, themes, motion, prose
  lib/route.ts                 hash routes (+ legacy #threadId)
  lib/theme.ts                 System / Light / Dark
  lib/format.ts                times, durations, grouping by date (moved from panels)
  lib/serverMeta.ts            monogram, hue, friendly name, suggestions per server
  components/ui/               Button, IconButton, Badge, StatusDot, Kbd, Tooltip, Dialog,
                               Sheet, Menu, Skeleton, Toast, EmptyState, Callout, Tile
  components/shell/            AppShell, Sidebar, CommandPalette, ConnectionBanner
  components/chat/             ChatView, MessageList, UserMessage, AssistantMessage,
                               Markdown, CodeBlock, StatusLine, RunSteps, StepRow,
                               ApprovalCard, InputRequestItem, Composer, EmptyChat,
                               Attachments, ModelMenu, ScrollToLatest
  components/inspector/        Inspector, StepDetail
  views/                       IntegrationsView, ActivityView, SchedulesView, MemoryView,
                               LoginPage
hooks/useThread.ts             + step timing (tool_call/tool_result timestamps), live phase
```

`useThread` keeps its contract (`send`, `answer`, `stop`, `retry`, server reload after each
run). It adds `steps` timing and a derived `phase`, and handles `tool_call` events (today they
are ignored).

### Phases (each one ships working, passes typecheck, build and e2e)

1. **Foundation:** tokens, themes, fonts, UI primitives, the app shell with routes, the
   sidebar restyle, toasts, dialogs instead of `confirm()`.
2. **Chat core:** message rendering, markdown and code, streaming smoothness, scroll
   behaviour, composer, empty state, skeletons, error/retry.
3. **Agent activity:** run steps with live status and timings, inline approvals, the
   inspector.
4. **Integrations view:** list, detail, usage, tools, OAuth flows restyled.
5. **Command palette, mobile layout, collapsible sidebar.**
6. **Activity, Schedules, Memory and Login views.**
7. **Polish and QA:** edge states, reduced motion, a11y pass, Playwright screenshots in
   both themes at 1440 / 1024 / 390 px, e2e green, entry in `plan.md`.

### Keeping tests green

E2E specs (`frontend/e2e/*.spec.ts`) select by these hooks; they are kept, or the specs are
updated in the same commit:
- test ids: `chat` (with `data-state`), `assistant-message`, `tool-card` (with
  `data-status`), `approval-panel`, `attachment(s)`, `file-input`, `memory-panel`,
  `activity-panel`, `conversation`, `turn`, `tool-call-row`, `report-preview`
- labels: Message, Edit message, Search conversations, Model for this conversation
- buttons: New chat, Send, Stop, Regenerate, Approve, Memory, Servers (→ Integrations),
  Activity, Close
- texts: "What can I do for you?" and "Working…" (the specs change with the new copy)

Checks per phase: `npm run typecheck`, `npm run build`, `make e2e` (real stack). Visual
checks use Playwright screenshots.

### Optional backend additions (small, additive, need a unit test each)

They are not needed for the plan; each makes one part better. All three are done
(2026-12-12): phase events from LangGraph's `tasks` stream, durations from the existing
`GET /threads/{id}/audit` (now the latest 200 calls), and an `at` time on each message.
1. **`phase` events** (`preparing` / `selecting_tools` / `calling_model` / `compacting`) from
   the graph nodes: a truer status line during the 1–5 s before the first token.
2. **Tool durations in `GET /threads/{id}`** (from the audit log): timings for past turns,
   not only live ones.
3. **Message timestamps** in the thread detail: "2:14 PM" on hover.

The event contract in `runs.py` only gains new types; old clients ignore them.

## 6. Out of scope

- Visual changes to the backend or to MCP servers.
- New product features without an API: pinning, folders, sharing, multi-user admin screens.
- Rewriting working logic: OAuth popup flow, SSE parser, auth and attachments upload stay
  as they are.
