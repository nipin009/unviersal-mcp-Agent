import { ArrowUpRight } from "lucide-react";
import { greeting } from "../../lib/format";
import { serverName, suggestionsFor } from "../../lib/serverMeta";
import { Logo } from "../shell/Logo";
import { ServerTile } from "../ui";

/** A new conversation: greeting, and starter prompts for the integrations that are connected. */
export function EmptyChat({
  name,
  connected,
  toolCount,
  onPick,
  onOpenIntegrations,
}: {
  name: string;
  connected: string[];
  toolCount: number;
  onPick: (text: string) => void;
  onOpenIntegrations: () => void;
}) {
  const suggestions = suggestionsFor(connected);
  const shown = connected.filter((s) => s !== "documents" && s !== "schedules").slice(0, 9);
  return (
    <div className="mx-auto flex min-h-full w-full max-w-[720px] flex-col justify-center px-5 py-10">
      <div className="animate-rise-in">
        <Logo size={36} className="mb-5" />
        <p className="text-[15px] text-fg-muted">
          {greeting()}
          {name ? `, ${name}` : ""}
        </p>
        <h2 className="mt-1 text-[28px] font-semibold tracking-[-0.025em] text-fg">What can I do for you?</h2>
        <p className="mt-2 max-w-lg text-[14px] text-fg-muted">
          I can use {toolCount} tools across {connected.length} connected integrations. Anything that changes your data waits for your approval.
        </p>
      </div>

      {suggestions.length > 0 && (
        <div className="mt-8 grid gap-2.5 sm:grid-cols-2">
          {suggestions.map((s, i) => (
            <button
              key={s.text}
              type="button"
              onClick={() => onPick(s.text)}
              style={{ animationDelay: `${60 + i * 40}ms` }}
              className="group flex animate-rise-in items-start gap-3 rounded-2xl border border-border bg-surface-1 p-3.5 text-left transition-[border-color,background-color,transform] duration-200 hover:-translate-y-px hover:border-border-strong hover:bg-surface-2"
            >
              <ServerTile name={s.server} size="md" />
              <span className="min-w-0 flex-1">
                <span className="block text-[11.5px] font-medium text-fg-subtle">{serverName(s.server)}</span>
                <span className="mt-0.5 block text-[13.5px] leading-snug text-fg">{s.text}</span>
              </span>
              <ArrowUpRight size={15} className="mt-0.5 shrink-0 text-fg-subtle opacity-0 transition-opacity group-hover:opacity-100" />
            </button>
          ))}
        </div>
      )}

      {shown.length > 0 && (
        <button
          type="button"
          onClick={onOpenIntegrations}
          className="mt-6 flex w-fit animate-fade-in items-center gap-2 rounded-full border border-border py-1 pr-3 pl-1.5 text-[12px] text-fg-muted transition-colors [animation-delay:240ms] hover:border-border-strong hover:text-fg"
        >
          <span className="flex -space-x-1">
            {shown.map((s) => (
              <ServerTile key={s} name={s} size="sm" className="ring-2 !ring-bg" />
            ))}
          </span>
          {connected.length} integrations connected
        </button>
      )}
    </div>
  );
}
