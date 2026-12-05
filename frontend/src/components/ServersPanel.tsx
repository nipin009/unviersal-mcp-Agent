import { Link2, RefreshCw, Unlink, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ServerStatus, ToolInfo } from "../api/types";
import { Badge, Button, RiskBadge, Spinner } from "./ui";

const STATE_STYLE: Record<ServerStatus["state"], string> = {
  connected: "bg-emerald-500",
  connecting: "bg-amber-400 animate-pulse",
  failed: "bg-red-500",
  unavailable: "bg-zinc-400",
  needs_auth: "bg-sky-500",
  disabled: "bg-zinc-300",
  stopped: "bg-zinc-300",
};

export function ServersPanel({
  tools,
  isAdmin,
  onClose,
  onChanged,
}: {
  tools: ToolInfo[];
  isAdmin: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [servers, setServers] = useState<ServerStatus[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [oauthError, setOauthError] = useState<string | null>(null);

  const load = () => api.servers().then(setServers).catch(() => setServers([]));
  useEffect(() => {
    void load();
  }, []);

  // OAuth: the popup is opened synchronously (inside the click) so browsers don't block it,
  // then pointed at the provider once the API returns the authorization URL.
  useEffect(() => {
    function onMessage(e: MessageEvent) {
      if (e.data?.type === "nexus-oauth") {
        void load();
        onChanged();
      }
    }
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onChanged]);

  async function connect(name: string) {
    const popup = window.open("about:blank", `nexus-oauth-${name}`, "width=560,height=720");
    setBusy(name);
    setOauthError(null);
    try {
      const { authorize_url } = await api.oauthStart(name);
      if (popup) popup.location.href = authorize_url;
      else window.location.href = authorize_url;
      // Fallback for browsers that drop window.opener: refresh when the popup closes.
      const timer = window.setInterval(() => {
        if (!popup || popup.closed) {
          window.clearInterval(timer);
          void load();
          onChanged();
        }
      }, 1000);
    } catch (err) {
      popup?.close();
      setOauthError(`${name}: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(null);
    }
  }

  async function disconnect(name: string) {
    if (!window.confirm(`Disconnect ${name}? Nexus will forget its tokens.`)) return;
    setBusy(name);
    try {
      await api.oauthDisconnect(name);
      await load();
      onChanged();
    } finally {
      setBusy(null);
    }
  }

  async function restart(name: string) {
    setBusy(name);
    try {
      await api.restartServer(name);
      await load();
      onChanged();
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="fixed inset-0 z-20 flex justify-end bg-black/20" onClick={onClose}>
      <div
        className="flex h-full w-full max-w-md flex-col border-l border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="MCP servers"
      >
        <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
          <div>
            <h2 className="font-semibold">MCP servers</h2>
            <p className="text-xs text-zinc-500">
              {tools.length} tools from {servers?.filter((s) => s.state === "connected").length ?? "…"} connected servers
            </p>
          </div>
          <Button variant="ghost" onClick={onClose} aria-label="Close">
            <X size={16} />
          </Button>
        </div>
        <div className="flex-1 space-y-2 overflow-y-auto p-4">
          {servers === null && <Spinner />}
          {oauthError && (
            <p className="rounded-md bg-red-50 p-2 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">{oauthError}</p>
          )}
          {servers?.map((s) => {
            const own = tools.filter((t) => t.server === s.name);
            return (
              <div key={s.name} className="rounded-lg border border-zinc-200 dark:border-zinc-800">
                <div className="flex items-start gap-3 p-3">
                  <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${STATE_STYLE[s.state]}`} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{s.name}</span>
                      <Badge className="bg-zinc-50 text-zinc-600 ring-zinc-500/20 dark:bg-zinc-800 dark:text-zinc-300">
                        {s.transport}
                      </Badge>
                      <span className="text-xs text-zinc-500">{s.state}</span>
                    </div>
                    {s.description && <p className="mt-0.5 line-clamp-2 text-xs text-zinc-500">{s.description}</p>}
                    {s.error && s.state !== "needs_auth" && (
                      <p className="mt-1 text-xs break-words text-red-600">{s.error}</p>
                    )}
                    {s.state === "needs_auth" && (
                      <p className="mt-1 text-xs text-sky-700 dark:text-sky-400">
                        {isAdmin ? "Connect your account to use these tools." : "An admin must connect this account."}
                      </p>
                    )}
                    {s.oauth && s.state === "connected" && (
                      <p className="mt-1 text-[11px] text-zinc-500">
                        Signed in · {s.oauth.scopes.length} scopes{s.oauth.refreshable ? " · auto-refresh" : ""}
                      </p>
                    )}
                    {own.length > 0 && (
                      <button
                        type="button"
                        className="mt-1 text-xs text-indigo-600 hover:underline dark:text-indigo-400"
                        onClick={() => setExpanded(expanded === s.name ? null : s.name)}
                      >
                        {expanded === s.name ? "Hide" : "Show"} {own.length} tools
                      </button>
                    )}
                  </div>
                  {isAdmin && s.auth === "oauth" && s.state !== "unavailable" && s.state !== "disabled" && (
                    s.oauth ? (
                      <Button variant="ghost" onClick={() => disconnect(s.name)} disabled={busy !== null} title="Disconnect account">
                        <Unlink size={14} />
                      </Button>
                    ) : (
                      <Button onClick={() => connect(s.name)} disabled={busy !== null} data-testid={`connect-${s.name}`}>
                        {busy === s.name ? <Spinner /> : <Link2 size={14} />} Connect
                      </Button>
                    )
                  )}
                  {isAdmin && s.transport !== "builtin" && s.state !== "disabled" && s.state !== "unavailable" && s.state !== "needs_auth" && (
                    <Button variant="ghost" onClick={() => restart(s.name)} disabled={busy !== null} title="Reconnect">
                      {busy === s.name ? <Spinner /> : <RefreshCw size={14} />}
                    </Button>
                  )}
                </div>
                {expanded === s.name && (
                  <ul className="divide-y divide-zinc-100 border-t border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
                    {own.map((t) => (
                      <li key={t.name} className="px-3 py-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs">{t.tool}</span>
                          <RiskBadge risk={t.risk} />
                          {t.approval !== "auto" && <span className="text-[11px] text-zinc-500">approval: {t.approval}</span>}
                        </div>
                        <p className="mt-0.5 line-clamp-2 text-xs text-zinc-500">{t.description}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
