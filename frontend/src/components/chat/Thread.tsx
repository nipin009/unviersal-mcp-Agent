import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

export type BeadKind = "done" | "changed" | "failed" | "off" | "waiting" | "running";

const LOOK: Record<BeadKind, string> = {
  done: "",
  changed: "bead-changed",
  failed: "bead-failed",
  off: "bead-off",
  waiting: "bead-open",
  running: "bead-open bead-running",
};

/** One row on the thread: a bead with what the step did, or (without a bead) the agent's words. */
export function ThreadRow({ icon: Icon, kind = "done", label, children }: { icon?: LucideIcon; kind?: BeadKind; label?: string; children: ReactNode }) {
  return (
    <div className={`trow animate-fade-in ${Icon ? "" : "trow-text"}`}>
      <div className="trow-gutter">
        {Icon ? (
          <span className={`bead ${LOOK[kind]}`} role={label ? "img" : undefined} aria-label={label} title={label}>
            <Icon size={20} strokeWidth={1.8} aria-hidden />
          </span>
        ) : (
          <>
            <svg viewBox="0 0 44 100" preserveAspectRatio="none" className="trow-curve" aria-hidden>
              <path d="M22 0C22 18 37 24 31 48C26 68 22 80 22 100" fill="none" stroke="var(--c-accent)" strokeWidth="2.5" vectorEffect="non-scaling-stroke" strokeLinecap="round" />
            </svg>
            <span className="trow-knot" aria-hidden />
          </>
        )}
      </div>
      <div className="min-w-0 flex-1 pb-6">{children}</div>
    </div>
  );
}
