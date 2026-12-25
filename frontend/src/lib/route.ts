import { useCallback, useEffect, useState } from "react";

/** Views, kept in the URL hash: #/c/{id}, #/integrations, ... Old links (#{id}) still work. */
export type Route =
  | { view: "chat"; threadId: string | null }
  | { view: "integrations"; server: string | null }
  | { view: "activity" }
  | { view: "schedules" }
  | { view: "memory" }
  | { view: "files" }
  | { view: "profile" };

export function parseHash(hash: string): Route {
  const h = hash.replace(/^#/, "");
  const parts = h.replace(/^\//, "").split("/").filter(Boolean);
  if (!h.startsWith("/")) return { view: "chat", threadId: h || null }; // legacy #threadId
  switch (parts[0]) {
    case "c":
      return { view: "chat", threadId: parts[1] ?? null };
    case "integrations":
      return { view: "integrations", server: parts[1] ? decodeURIComponent(parts[1]) : null };
    case "activity":
    case "schedules":
    case "memory":
    case "files":
    case "profile":
      return { view: parts[0] };
    default:
      return { view: "chat", threadId: null };
  }
}

export function hashOf(r: Route): string {
  switch (r.view) {
    case "chat":
      return r.threadId ? `#/c/${r.threadId}` : "#/c";
    case "integrations":
      return r.server ? `#/integrations/${encodeURIComponent(r.server)}` : "#/integrations";
    default:
      return `#/${r.view}`;
  }
}

export function useRoute() {
  const [route, setRoute] = useState<Route>(() => parseHash(location.hash));
  useEffect(() => {
    const onHash = () => setRoute(parseHash(location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  /** replace: don't add a history entry (e.g. landing on the latest conversation). */
  const navigate = useCallback((r: Route, replace = false) => {
    const h = hashOf(r);
    if (location.hash !== h) {
      if (replace) history.replaceState(null, "", h);
      else history.pushState(null, "", h);
    }
    setRoute(r);
  }, []);
  return { route, navigate };
}
