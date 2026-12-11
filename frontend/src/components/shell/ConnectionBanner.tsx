import { WifiOff } from "lucide-react";
import { useEffect, useState } from "react";

/** A thin bar shown while the API can't be reached; it checks every few seconds and hides itself once it answers. */
export function ConnectionBanner() {
  const [down, setDown] = useState(false);

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    async function probe() {
      let ok = navigator.onLine;
      if (ok) {
        try {
          const res = await fetch("/api/health/live", { cache: "no-store", signal: AbortSignal.timeout(4000) });
          ok = res.ok;
        } catch {
          ok = false;
        }
      }
      if (stopped) return;
      setDown(!ok);
      timer = window.setTimeout(probe, ok ? 30_000 : 4_000);
    }
    void probe();
    const wake = () => {
      window.clearTimeout(timer);
      void probe();
    };
    window.addEventListener("online", wake);
    window.addEventListener("offline", wake);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      window.removeEventListener("online", wake);
      window.removeEventListener("offline", wake);
    };
  }, []);

  if (!down) return null;
  return (
    <div role="status" className="flex shrink-0 animate-fade-in items-center justify-center gap-2 border-b border-warn/30 bg-warn-soft px-4 py-1.5 text-[12.5px] text-warn">
      <WifiOff size={13} aria-hidden />
      {navigator.onLine ? "Can't reach the Nexus server. Retrying…" : "You're offline. Retrying when the connection is back…"}
    </div>
  );
}
