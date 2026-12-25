import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { HugoFace } from "../shell/HugoFace";

export type BeadKind = "done" | "changed" | "failed" | "off" | "waiting" | "running";

const LOOK: Record<BeadKind, string> = {
  done: "",
  changed: "bead-changed",
  failed: "bead-failed",
  off: "bead-off",
  waiting: "bead-open",
  running: "bead-open bead-running",
};

/** One row on the thread: a bead with what the step did, Hugo himself while he works, or (without
 * a bead) his words. */
export function ThreadRow({ icon: Icon, working = false, kind = "done", label, children }: { icon?: LucideIcon; working?: boolean; kind?: BeadKind; label?: string; children: ReactNode }) {
  return (
    <div className={`trow animate-fade-in ${Icon || working ? "" : "trow-text"}`}>
      <div className="trow-gutter">
        {working ? (
          <HugoFace size={30} busy className="relative" />
        ) : Icon ? (
          <span className={`bead ${LOOK[kind]}`} role={label ? "img" : undefined} aria-label={label} title={label}>
            <Icon size={14} aria-hidden />
          </span>
        ) : (
          <>
            <svg viewBox="0 0 44 100" preserveAspectRatio="none" className="trow-curve" aria-hidden>
              <path d="M22 0C22 18 37 24 31 48C26 68 22 80 22 100" fill="none" stroke="var(--c-accent)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" strokeLinecap="round" />
            </svg>
            <span className="trow-knot" aria-hidden />
          </>
        )}
      </div>
      <div className="min-w-0 flex-1 pb-4">{children}</div>
    </div>
  );
}
