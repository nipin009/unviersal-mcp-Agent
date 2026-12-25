import { ArrowLeft, Blocks, ChevronDown, KeyRound, Link2, Lock, RefreshCw, Search, Unlink, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { MetricsOverview, ServerStatus, ToolInfo } from "../api/types";
import { Badge, Button, Callout, EmptyState, RiskBadge, ServerTile, Skeleton, Spinner, StatusDot, useConfirm, useToast, type Tone } from "../components/ui";
import { MobileMenuButton } from "../components/shell/ShellContext";
import { fmtMs, fmtNum } from "../lib/format";
import { serverName } from "../lib/serverMeta";

type State = ServerStatus["state"];

const STATE: Record<State, { label: string; tone: Tone; pulse?: boolean }> = {
  connected: { label: "Connected", tone: "ok" },
  connecting: { label: "Connecting…", tone: "warn", pulse: true },
  needs_auth: { label: "Needs sign-in", tone: "warn" },
  failed: { label: "Failed", tone: "danger" },
  unavailable: { label: "Not configured", tone: "neutral" },
  disabled: { label: "Disabled", tone: "neutral" },
  stopped: { label: "Stopped", tone: "neutral" },
};

type Filter = "all" | "connected" | "auth" | "problems";
const GROUP_OF = (s: State): "attention" | "connected" | "off" =>
  s === "failed" || s === "needs_auth" ? "attention" : s === "connected" || s === "connecting" ? "connected" : "off";
const GROUP_LABEL = { attention: "Needs attention", connected: "Connected", off: "Not available" };

const TRANSPORT: Record<ServerStatus["transport"], string> = { stdio: "Local process", http: "Remote · HTTP", builtin: "Built-in" };
const AUTH: Record<ServerStatus["auth"], string> = { none: "No sign-in", bearer: "Access token", oauth: "OAuth" };
const APPROVAL: Record<ToolInfo["approval"], string | null> = { auto: null, ask: "asks first", always: "always asks", deny: "blocked" };

/** MCP servers as integrations: state, sign-in, usage and tools (Raycast-style list + detail). */
export function IntegrationsView({
  tools,
  isAdmin,
  selected,
  onSelect,
  onChanged,
}: {
  tools: ToolInfo[];
  isAdmin: boolean;
  selected: string | null;
  onSelect: (name: string | null) => void;
  onChanged: () => void;
}) {
  const toast = useToast();
  const confirm = useConfirm();
  // Until the server has said otherwise, tell people the admin can see it.
  const [adminSees, setAdminSees] = useState(true);
  useEffect(() => {
    api.authProviders().then((p) => setAdminSees(p.admin_sees_private), () => {});
  }, []);
  const [servers, setServers] = useState<ServerStatus[] | null>(null);
  const [usage, setUsage] = useState<MetricsOverview["servers"]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const load = useCallback(() => api.servers().then(setServers).catch(() => setServers((s) => s ?? [])), []);
  useEffect(() => {
    void load();
    api
      .metrics(7, true)
      .then((m) => setUsage(m.servers))
      .catch(() => undefined);
  }, [load]);
  const refresh = useCallback(() => {
    void load();
    onChanged();
  }, [load, onChanged]);

  // While something connects, check again shortly.
  useEffect(() => {
    if (!servers?.some((s) => s.state === "connecting")) return;
    const t = setTimeout(() => refresh(), 2000); // its tools too, once it is there
    return () => clearTimeout(t);
  }, [servers, refresh]);

  // OAuth: the popup posts a message when the provider sends the user back.
  useEffect(() => {
    function onMessage(e: MessageEvent) {
      if (e.data?.type === "nexus-oauth") {
        refresh();
        toast.show("Account connected", { kind: "success" });
      }
    }
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [refresh, toast]);

  async function connect(name: string) {
    if (!isAdmin && adminSees) {
      const ok = await confirm({
        title: `Connect your ${serverName(name)} account?`,
        description:
          "Hugo uses it only in your own chats. The person who runs this Hugo can read what Hugo gets from it for you (such as messages, events or files) and its answers, in the activity log. They can't use your account.",
        confirm: "I agree, connect",
      });
      if (!ok) return;
    }
    // Opened inside the click so browsers don't block it, then pointed at the provider.
    const popup = window.open("about:blank", `nexus-oauth-${name}`, "width=560,height=720");
    setBusy(name);
    try {
      const { authorize_url } = await api.oauthStart(name);
      if (popup) popup.location.href = authorize_url;
      else window.location.href = authorize_url;
      // Fallback for browsers that drop window.opener: refresh when the popup closes.
      const timer = window.setInterval(() => {
        if (!popup || popup.closed) {
          window.clearInterval(timer);
          refresh();
        }
      }, 1000);
    } catch (err) {
      popup?.close();
      toast.show(`${serverName(name)}: ${err instanceof Error ? err.message : String(err)}`, { kind: "error" });
    } finally {
      setBusy(null);
    }
  }

  async function disconnect(name: string) {
    const ok = await confirm({
      title: `Disconnect ${serverName(name)}?`,
      description: "Hugo will forget its tokens. You can connect the account again at any time.",
      confirm: "Disconnect",
      danger: true,
    });
    if (!ok) return;
    setBusy(name);
    try {
      await api.oauthDisconnect(name);
      refresh();
      toast.show(`${serverName(name)} disconnected`, { kind: "success" });
    } catch (err) {
      toast.show(`Disconnect failed: ${err instanceof Error ? err.message : String(err)}`, { kind: "error" });
    } finally {
      setBusy(null);
    }
  }

  async function restart(name: string) {
    setBusy(name);
    try {
      const s = await api.restartServer(name);
      setServers((all) => all?.map((x) => (x.name === name ? s : x)) ?? null);
      onChanged();
      toast.show(s.state === "connected" ? `${serverName(name)} reconnected` : `${serverName(name)}: ${STATE[s.state].label}`, {
        kind: s.state === "connected" ? "success" : "error",
      });
    } catch (err) {
      toast.show(`Reconnect failed: ${err instanceof Error ? err.message : String(err)}`, { kind: "error" });
    } finally {
      setBusy(null);
    }
  }

  const q = query.trim().toLowerCase();
  const toolsBy = useMemo(() => {
    const m = new Map<string, ToolInfo[]>();
    for (const t of tools) m.set(t.server, [...(m.get(t.server) ?? []), t]);
    return m;
  }, [tools]);

  const visible = useMemo(() => {
    const all = servers ?? [];
    return all
      .filter((s) =>
        filter === "connected" ? s.state === "connected" : filter === "auth" ? s.state === "needs_auth" : filter === "problems" ? s.state === "failed" || s.state === "unavailable" : true,
      )
      .map((s) => {
        const hits = q ? (toolsBy.get(s.name) ?? []).filter((t) => `${t.tool} ${t.title ?? ""} ${t.description}`.toLowerCase().includes(q)).length : 0;
        const match = !q || `${s.name} ${serverName(s.name)} ${s.description}`.toLowerCase().includes(q) || hits > 0;
        return { s, hits, match };
      })
      .filter((x) => x.match);
  }, [servers, filter, q, toolsBy]);

  const groups = (["attention", "connected", "off"] as const)
    .map((g) => [g, visible.filter((x) => GROUP_OF(x.s.state) === g)] as const)
    .filter(([, xs]) => xs.length);
  const flat = groups.flatMap(([, xs]) => xs.map((x) => x.s.name));
  const current = servers?.find((s) => s.name === selected) ?? null;

  // Select the first server on wide screens when nothing is selected.
  useEffect(() => {
    if (!selected && flat[0] && window.matchMedia("(min-width: 900px)").matches) onSelect(flat[0]);
  }, [selected, flat, onSelect]);

  const connectedCount = servers?.filter((s) => s.state === "connected").length ?? 0;
  const counts = {
    all: servers?.length ?? 0,
    connected: connectedCount,
    auth: servers?.filter((s) => s.state === "needs_auth").length ?? 0,
    problems: servers?.filter((s) => s.state === "failed" || s.state === "unavailable").length ?? 0,
  };

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" data-testid="integrations">
      <header className="shrink-0 border-b border-border px-4 pt-4 pb-4 sm:px-8 sm:pt-7">
        <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <MobileMenuButton />
              <h1 className="display-type text-[22px] leading-tight text-fg">Integrations</h1>
            </div>
            <p className="mt-0.5 text-[13px] text-fg-muted">
              {servers ? (
                <>
                  {connectedCount} of {servers.length} connected · {tools.length} tools available to Hugo
                </>
              ) : (
                "Loading…"
              )}
            </p>
          </div>
          <div className="relative w-full sm:w-80">
            <Search size={13} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-fg-subtle" />
            <input
              className="h-8 w-full rounded-lg border border-border-strong bg-surface-1 pr-8 pl-9 text-[13px] text-fg outline-none placeholder:text-fg-subtle focus:border-fg"
              placeholder="Search integrations and tools…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setQuery("");
                if (e.key === "ArrowDown") listRef.current?.querySelector<HTMLButtonElement>("button[data-row]")?.focus();
              }}
              aria-label="Search integrations"
            />
            {query && (
              <button type="button" className="absolute top-1/2 right-2.5 -translate-y-1/2 text-fg-subtle hover:text-fg" onClick={() => setQuery("")} aria-label="Clear search">
                <X size={13} />
              </button>
            )}
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-1.5" role="group" aria-label="Filter">
          {(
            [
              ["all", "All"],
              ["connected", "Connected"],
              ["auth", "Needs sign-in"],
              ["problems", "Problems"],
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              type="button"
              onClick={() => setFilter(k)}
              aria-pressed={filter === k}
              className={`flex h-7 items-center gap-1.5 rounded-full border px-3 text-[12.5px] transition-colors ${
                filter === k ? "border-transparent bg-fg text-bg" : "border-border text-fg-muted hover:border-border-strong hover:text-fg"
              }`}
            >
              {label}
              <span className={`tabular-nums ${filter === k ? "opacity-70" : "text-fg-subtle"}`}>{counts[k]}</span>
            </button>
          ))}
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <div
          ref={listRef}
          className={`min-h-0 w-full shrink-0 overflow-y-auto border-r border-border p-3 min-[900px]:w-[360px] xl:w-[400px] ${current ? "max-[899px]:hidden" : ""}`}
          onKeyDown={(e) => {
            if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
            e.preventDefault();
            const rows = [...(listRef.current?.querySelectorAll<HTMLButtonElement>("button[data-row]") ?? [])];
            const i = rows.indexOf(document.activeElement as HTMLButtonElement);
            const next = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))];
            next?.focus();
            next?.click();
          }}
        >
          {servers === null ? (
            <div className="space-y-2 p-1">
              {Array.from({ length: 7 }, (_, i) => (
                <Skeleton key={i} className="h-11 w-full !rounded-xl" />
              ))}
            </div>
          ) : visible.length === 0 ? (
            <EmptyState icon={<Search size={15} />} title="No integrations match">
              Try another word, or{" "}
              <button
                type="button"
                className="text-accent-fg hover:underline"
                onClick={() => {
                  setQuery("");
                  setFilter("all");
                }}
              >
                show all
              </button>
              .
            </EmptyState>
          ) : (
            groups.map(([g, xs]) => (
              <div key={g} className="mb-4">
                <div className="px-2 pb-1.5 text-[12px] font-medium text-fg-subtle">
                  {GROUP_LABEL[g]} · {xs.length}
                </div>
                <div className="space-y-0.5">
                  {xs.map(({ s, hits }) => (
                    <ServerRow key={s.name} server={s} tools={toolsBy.get(s.name)?.length ?? s.tools} hits={hits} active={s.name === selected} onClick={() => onSelect(s.name)} />
                  ))}
                </div>
              </div>
            ))
          )}
        </div>

        <div className={`min-h-0 min-w-0 flex-1 overflow-y-auto ${current ? "" : "max-[899px]:hidden"}`}>
          {current ? (
            <ServerDetail
              key={current.name}
              server={current}
              tools={toolsBy.get(current.name) ?? []}
              usage={usage.find((u) => u.server === current.name)}
              isAdmin={isAdmin}
              adminSees={adminSees}
              busy={busy === current.name}
              anyBusy={busy !== null}
              query={q}
              onBack={() => onSelect(null)}
              onConnect={() => void connect(current.name)}
              onDisconnect={() => void disconnect(current.name)}
              onRestart={() => void restart(current.name)}
            />
          ) : (
            servers !== null && (
              <EmptyState icon={<Blocks size={15} />} title="Select an integration">
                See its connection, sign-in, usage and the tools it gives Hugo.
              </EmptyState>
            )
          )}
        </div>
      </div>
    </div>
  );
}

function ServerRow({ server: s, tools, hits, active, onClick }: { server: ServerStatus; tools: number; hits: number; active: boolean; onClick: () => void }) {
  const st = STATE[s.state];
  return (
    <button
      type="button"
      data-row
      onClick={onClick}
      aria-current={active ? "true" : undefined}
      className={`flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-left transition-colors outline-none ${
        active ? "bg-surface-2 ring-1 ring-border-strong" : "hover:bg-surface-2/70 focus-visible:bg-surface-2"
      }`}
    >
      <ServerTile name={s.name} size="lg" className={s.state === "unavailable" || s.state === "disabled" ? "opacity-50 grayscale" : ""} />
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline gap-2">
          <span className="truncate text-[13px] font-medium text-fg">{serverName(s.name)}</span>
          <span className="truncate font-mono text-[12px] text-fg-subtle">{s.name}</span>
        </span>
        <span className="mt-0.5 block truncate text-[12.5px] text-fg-subtle">{hits ? `${hits} matching tool${hits === 1 ? "" : "s"}` : s.description || TRANSPORT[s.transport]}</span>
      </span>
      <span className="flex shrink-0 flex-col items-end gap-1">
        <span className="flex items-center gap-1.5 text-[12.5px] text-fg-muted">
          <StatusDot tone={st.tone} pulse={st.pulse} />
          {st.label}
        </span>
        {tools > 0 && <span className="text-[12px] text-fg-subtle tabular-nums">{tools} tools</span>}
      </span>
    </button>
  );
}

function ServerDetail({
  server: s,
  tools,
  usage,
  isAdmin,
  adminSees,
  busy,
  anyBusy,
  query,
  onBack,
  onConnect,
  onDisconnect,
  onRestart,
}: {
  server: ServerStatus;
  tools: ToolInfo[];
  usage: MetricsOverview["servers"][number] | undefined;
  isAdmin: boolean;
  adminSees: boolean;
  busy: boolean;
  anyBusy: boolean;
  query: string;
  onBack: () => void;
  onConnect: () => void;
  onDisconnect: () => void;
  onRestart: () => void;
}) {
  const [toolQuery, setToolQuery] = useState(query);
  const st = STATE[s.state];
  const canOAuth = s.auth === "oauth" && s.state !== "unavailable" && s.state !== "disabled";
  const canRestart = isAdmin && s.transport !== "builtin" && s.state !== "disabled" && s.state !== "unavailable" && s.state !== "needs_auth";
  const tq = toolQuery.trim().toLowerCase();
  const shownTools = tq ? tools.filter((t) => `${t.tool} ${t.title ?? ""} ${t.description}`.toLowerCase().includes(tq)) : tools;
  const risky = tools.filter((t) => t.approval !== "auto").length;

  return (
    <div className="mx-auto max-w-3xl animate-fade-in px-6 py-6" data-testid="integration-detail">
      <button type="button" onClick={onBack} className="mb-4 flex items-center gap-1 text-[13px] text-fg-muted hover:text-fg min-[900px]:hidden">
        <ArrowLeft size={13} /> All integrations
      </button>
      <div className="flex flex-wrap items-start gap-4">
        <ServerTile name={s.name} size="lg" />
        <div className="min-w-0 flex-1">
          <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-fg">{serverName(s.name)}</h2>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <span className="font-mono text-[12.5px] text-fg-subtle">{s.name}</span>
            <Badge>{TRANSPORT[s.transport]}</Badge>
            <Badge tone={s.auth === "oauth" ? "info" : "neutral"}>
              {s.auth !== "none" && <KeyRound size={11} />}
              {AUTH[s.auth]}
            </Badge>
          </div>
        </div>
        <div className="flex gap-2">
          {canOAuth &&
            (s.oauth ? (
              <Button variant="secondary" onClick={onDisconnect} disabled={anyBusy}>
                <Unlink size={13} /> Disconnect
              </Button>
            ) : (
              <Button variant="primary" onClick={onConnect} disabled={anyBusy} data-testid={`connect-${s.name}`}>
                {busy ? <Spinner /> : <Link2 size={13} />} Connect account
              </Button>
            ))}
          {canRestart && (
            <Button variant="secondary" onClick={onRestart} disabled={anyBusy} title="Reconnect">
              {busy ? <Spinner /> : <RefreshCw size={13} />} Reconnect
            </Button>
          )}
        </div>
      </div>
      {s.description && <p className="mt-4 text-[13px] leading-relaxed text-fg-muted">{s.description}</p>}
      {s.auth === "oauth" && canOAuth && (
        <p className="mt-3 flex items-start gap-1.5 text-[12.5px] leading-relaxed text-fg-subtle">
          <Lock size={12} className="mt-[3px] shrink-0" aria-hidden />
          <span>Your account works only in your own chats. {isAdmin ? "Other people connect their own, and you can't use theirs." : `Nobody else can use it. ${adminSees ? "The person who runs this Hugo can see what it reads there, and its answers, in the activity log." : "The person who runs this Hugo doesn't see what it reads there."}`}</span>
        </p>
      )}

      <div className="mt-5 grid gap-3 sm:grid-cols-2">
        <Card title="Status">
          <div className="flex items-center gap-2 text-[13.5px] font-medium text-fg">
            <StatusDot tone={st.tone} pulse={st.pulse || s.state === "connected"} />
            {st.label}
          </div>
          <p className="mt-1 text-[12.5px] text-fg-subtle">
            {s.state === "connected"
              ? `${s.tools} tools · MCP ${s.protocol_version ?? "–"}`
              : s.state === "needs_auth"
                ? "Connect your own account to give Hugo these tools."
                : s.state === "unavailable"
                  ? "Required settings are missing (see the README)."
                  : s.state === "disabled"
                    ? "Turned off in the server configuration."
                    : s.state === "failed"
                      ? "The server could not be started or reached."
                      : ""}
          </p>
        </Card>
        <Card title="Last 7 days (your runs)">
          {usage && usage.calls > 0 ? (
            <div className="grid grid-cols-3 gap-2">
              <Metric label="Calls" value={fmtNum(usage.calls)} />
              <Metric label="Errors" value={fmtNum(usage.errors)} tone={usage.errors ? "danger" : undefined} />
              <Metric label="Median" value={fmtMs(usage.p50_ms)} />
            </div>
          ) : (
            <p className="text-[12.5px] text-fg-subtle">Not used yet in this period.</p>
          )}
        </Card>
      </div>

      {s.error && s.state !== "needs_auth" && (
        <div className="mt-3">
          <Callout tone="danger">
            <span className="font-mono text-[12.5px] break-words">{s.error}</span>
          </Callout>
        </div>
      )}

      {s.oauth && (
        <Card title="Signed in" className="mt-3">
          <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1.5 text-[12.5px]">
            <dt className="text-fg-subtle">Connected</dt>
            <dd className="text-fg">{new Date(s.oauth.connected_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</dd>
            {s.oauth.expires_at && (
              <>
                <dt className="text-fg-subtle">Token expires</dt>
                <dd className="text-fg">
                  {new Date(s.oauth.expires_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
                  {s.oauth.refreshable && <span className="text-fg-subtle"> · renewed automatically</span>}
                </dd>
              </>
            )}
          </dl>
          {s.oauth.scopes.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {s.oauth.scopes.map((sc) => (
                <span key={sc} className="rounded-md border border-border bg-surface-2 px-1.5 py-0.5 font-mono text-[11.5px] text-fg-muted" title={sc}>
                  {sc.replace(/^https:\/\/www\.googleapis\.com\/auth\//, "")}
                </span>
              ))}
            </div>
          )}
        </Card>
      )}

      <section className="mt-7">
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <h3 className="text-[13.5px] font-semibold text-fg">Tools</h3>
          <span className="text-[12.5px] text-fg-subtle">
            {tools.length} available{risky ? ` · ${risky} ask for approval` : ""}
          </span>
          <div className="flex-1" />
          {tools.length > 6 && (
            <div className="relative w-56">
              <Search size={12} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-subtle" />
              <input
                className="h-7 w-full rounded-lg border border-border bg-surface-1 pr-2 pl-8 text-[12.5px] text-fg outline-none placeholder:text-fg-subtle focus:border-fg"
                placeholder="Filter tools"
                value={toolQuery}
                onChange={(e) => setToolQuery(e.target.value)}
                aria-label="Filter tools"
              />
            </div>
          )}
        </div>
        {tools.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border px-4 py-6 text-center text-[13px] text-fg-subtle">
            {s.state === "connected" ? "This server offers no tools." : "Tools appear once the server is connected."}
          </p>
        ) : shownTools.length === 0 ? (
          <p className="px-1 text-[13px] text-fg-subtle">No tools match “{toolQuery}”.</p>
        ) : (
          <ul className="divide-y divide-border overflow-hidden rounded-2xl bg-surface-1">
            {shownTools.map((t) => (
              <ToolRow key={t.name} tool={t} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function ToolRow({ tool: t }: { tool: ToolInfo }) {
  const [open, setOpen] = useState(false);
  const approval = APPROVAL[t.approval];
  return (
    <li>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-surface-2/60">
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="text-[13px] font-medium text-fg">{t.title ?? t.tool.replaceAll("_", " ")}</span>
            <span className="font-mono text-[12px] text-fg-subtle">{t.tool}</span>
          </span>
          <span className={`mt-0.5 text-[12.5px] leading-relaxed text-fg-muted ${open ? "block whitespace-pre-wrap" : "line-clamp-2"}`}>{t.description}</span>
          {open && t.reason && <span className="mt-1.5 block text-[12.5px] text-fg-subtle">Policy: {t.reason}</span>}
        </span>
        <span className="flex shrink-0 items-center gap-1.5">
          {approval && <Badge tone={t.approval === "deny" ? "danger" : "neutral"}>{approval}</Badge>}
          <RiskBadge risk={t.risk} />
          <ChevronDown size={13} className={`text-fg-subtle transition-transform ${open ? "rotate-180" : ""}`} />
        </span>
      </button>
    </li>
  );
}

function Card({ title, children, className = "" }: { title: string; children: ReactNode; className?: string }) {
  return (
    <div className={`rounded-2xl bg-surface-1 p-4 ${className}`}>
      <div className="mb-2 text-[12.5px] font-medium text-fg-subtle">{title}</div>
      {children}
    </div>
  );
}

function Metric({ label, value, tone }: { label: string; value: string; tone?: "danger" }) {
  return (
    <div>
      <div className={`text-[13.5px] font-semibold tabular-nums ${tone === "danger" ? "text-danger" : "text-fg"}`}>{value}</div>
      <div className="text-[12px] text-fg-subtle">{label}</div>
    </div>
  );
}
