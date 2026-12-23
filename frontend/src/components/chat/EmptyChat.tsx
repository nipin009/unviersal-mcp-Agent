import { useState, type ReactNode } from "react";
import { serverIcon, serverName, suggestionsFor } from "../../lib/serverMeta";

// Where the beads hang, matching the curve below (x in %, y in px).
const SPOTS = [
  { x: 14, y: 100 },
  { x: 32, y: 26 },
  { x: 50, y: 110 },
  { x: 68, y: 32 },
  { x: 86, y: 96 },
];

/** A new conversation: connected apps as beads on the thread; picking one drafts an idea. */
export function EmptyChat({ connected, onDraft, children }: { connected: string[]; onDraft: (text: string) => void; children: ReactNode }) {
  const [picked, setPicked] = useState<string | null>(null);
  const beads = suggestionsFor(connected, SPOTS.length);
  return (
    <div className="flex min-h-full flex-col">
      {beads.length > 0 && (
        <div role="group" aria-label="Start with an app" className="relative mt-[clamp(0px,9vh,96px)] h-[230px] shrink-0">
          <svg viewBox="0 0 1000 230" preserveAspectRatio="none" className="absolute inset-0 size-full" aria-hidden>
            <path
              d="M0 70C50 70 80 130 140 130S260 56 320 56 430 140 500 140 610 62 680 62 790 126 860 126 950 80 1000 80"
              fill="none"
              stroke="var(--c-accent)"
              strokeWidth="3"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
          {beads.map((b, i) => {
            const Icon = serverIcon(b.server);
            const on = picked === b.server;
            const spot = SPOTS[i]!;
            return (
              <button
                key={b.server}
                type="button"
                aria-pressed={on}
                title={b.text}
                onClick={() => {
                  setPicked(b.server);
                  onDraft(b.text);
                }}
                style={{ left: `${spot.x}%`, top: spot.y }}
                className="absolute -ml-[38px] flex w-[76px] flex-col items-center gap-2 transition-transform duration-200 ease-out hover:-translate-y-[3px]"
              >
                <span className={`grid size-[60px] place-items-center rounded-full transition-colors ${on ? "bg-accent text-on-accent" : "bg-fg text-bg"}`}>
                  <Icon size={25} strokeWidth={1.7} aria-hidden />
                </span>
                <span className={`bg-bg px-1 text-[14px] leading-tight whitespace-nowrap text-fg sm:text-[15px] ${on ? "font-semibold" : ""}`}>{serverName(b.server)}</span>
              </button>
            );
          })}
        </div>
      )}
      <div className={`mx-auto w-full max-w-[768px] px-4 pt-6 pb-8 sm:px-6 ${beads.length ? "" : "my-auto"}`}>
        <h2 className="display-type mb-6 text-[clamp(38px,4.6vw,60px)] leading-[1.05] !tracking-[-0.035em] text-fg">What can I do for you?</h2>
        {children}
        <p className="mt-4 max-w-[560px] text-[16px] text-fg-muted">
          {beads.length ? "Pick an app on the thread for an idea, or just type." : "Just type."} I’ll ask before I send or change anything.
        </p>
      </div>
    </div>
  );
}
