import { ArrowUpRight, Shuffle } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { useAuth } from "../../hooks/useAuth";
import { ideasFor, serverIcon, serverName, startersFor } from "../../lib/serverMeta";
import { HugoFace } from "../shell/HugoFace";
import { BEAD_SPOTS, LivingThread, type ThreadHandle } from "./LivingThread";

function greeting(): string {
  const h = new Date().getHours();
  return h < 5 ? "Hello" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

/** The start of a conversation: connected apps as beads on the thread. Picking one shows what it
 * can do; picking an idea puts it in the message box, ready to edit or send. */
export function EmptyChat({ connected, onDraft, children }: { connected: string[]; onDraft: (text: string) => void; children: ReactNode }) {
  const { user } = useAuth();
  const thread = useRef<ThreadHandle>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const apps = startersFor(connected);
  const size = BEAD_SPOTS.length;
  const pages = Math.ceil(apps.length / size);
  // The last page is filled up from the one before, so the thread is never half empty.
  const from = Math.max(0, Math.min((page % Math.max(pages, 1)) * size, apps.length - size));
  const shown = apps.slice(from, from + size);
  const name = user?.display_name?.trim().split(/\s+/)[0];
  const ideas = picked ? ideasFor(picked) : [];

  return (
    <div className="flex min-h-full flex-col">
      {apps.length > 0 && (
        <div className="relative mt-[clamp(8px,10vh,104px)]">
          <LivingThread
            ref={thread}
            label="Start with an app"
            beads={shown.map((server, i) => {
              const Icon = serverIcon(server);
              const on = picked === server;
              return {
                key: server,
                node: (
                  <button
                    type="button"
                    aria-pressed={on}
                    onClick={() => {
                      setPicked(on ? null : server);
                      thread.current?.pluck(BEAD_SPOTS[i]!, 3.4);
                    }}
                    className="group flex w-full flex-col items-center gap-1.5"
                  >
                    <span
                      className={`grid size-[42px] place-items-center rounded-full transition-[background-color,color,scale] duration-200 ease-out group-hover:scale-110 group-active:scale-95 ${on ? "scale-110 bg-accent text-on-accent" : "bg-fg text-bg"}`}
                    >
                      <Icon size={19} aria-hidden />
                    </span>
                    <span className={`bg-bg px-1 text-[12.5px] leading-tight whitespace-nowrap text-fg  ${on ? "font-semibold" : ""}`}>{serverName(server)}</span>
                  </button>
                ),
              };
            })}
          />
        </div>
      )}
      <div className={`mx-auto w-full max-w-[660px] px-4 pt-4 pb-10 sm:px-6 ${apps.length ? "" : "my-auto"}`}>
        <div className="mb-5 flex items-center gap-4 max-sm:gap-3">
          <HugoFace size={60} alive className="max-sm:size-12" />
          <h2 className="display-type text-[clamp(23px,2.6vw,33px)] leading-[1.13] !tracking-[-0.015em] text-fg">
            <span className="block text-fg-muted">
              {greeting()}
              {name ? `, ${name}` : ""}.
            </span>
            What can I do for you?
          </h2>
        </div>
        {children}
        {picked ? (
          <ul key={picked} className="-mx-2 mt-4" aria-label={`Ideas for ${serverName(picked)}`}>
            {ideas.map((idea, i) => (
              <li key={idea} className="animate-rise-in border-b border-border last:border-0" style={{ animationDelay: `${i * 45}ms` }}>
                <button
                  type="button"
                  onClick={() => onDraft(idea)}
                  className="group flex min-h-10 w-full items-center gap-3 rounded-lg px-2 py-2.5 text-left text-[13.5px] text-fg transition-[background-color,padding] duration-200 ease-out hover:bg-surface-2 hover:pl-4"
                >
                  <span className="min-w-0 flex-1">{idea}</span>
                  <ArrowUpRight size={14} className="shrink-0 -rotate-90 text-fg-subtle transition-colors group-hover:text-accent-fg" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
            <p className="text-[13px] text-fg-muted">{apps.length ? "Pick an app on the thread for ideas, or just type." : "Just type."} I’ll ask before I send or change anything.</p>
          </div>
        )}
        {pages > 1 && (
          <button
            type="button"
            onClick={() => {
              setPicked(null);
              setPage((p) => p + 1);
              thread.current?.pluck(0.5, 4);
            }}
            className="mt-3 -ml-2 flex h-8 items-center gap-2 rounded-lg px-2 text-[13px] font-medium text-fg transition-colors hover:bg-surface-2"
          >
            <Shuffle size={14} aria-hidden /> Show other apps
          </button>
        )}
      </div>
    </div>
  );
}
