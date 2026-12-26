import { Check, ChevronDown, Cloud, Cpu } from "lucide-react";
import * as M from "@radix-ui/react-dropdown-menu";
import { useState } from "react";
import type { ModelOption } from "../api/types";
import { useToast } from "./ui";

export const MODEL_PREF_KEY = "nexus.model";

/** Model for this conversation: the free local model or a hosted one (e.g. Gemini). Options
 * that can't be used yet (no API key) are listed but disabled, with the reason. */
export function ModelPicker({
  models,
  defaultId,
  value,
  disabled,
  ownData = false,
  onChange,
}: {
  models: ModelOption[];
  defaultId: string | null;
  value: string | null; // null = the default model
  disabled: boolean;
  ownData?: boolean; // the conversation has read the user's own data
  onChange: (id: string | null) => Promise<void>;
}) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const current = value ?? defaultId;
  const option = models.find((m) => m.id === current);
  if (models.length < 2 || !current) return null;
  // Picked, but the private model has taken over: say which one answers.
  const instead = ownData && !option?.local ? option?.private_model : null;
  const Icon = option?.local || instead ? Cpu : Cloud;

  async function pick(id: string) {
    if (id === current) return;
    setBusy(true);
    try {
      await onChange(id === defaultId ? null : id);
      localStorage.setItem(MODEL_PREF_KEY, id);
    } catch (err) {
      toast.show(`Couldn't switch model: ${err instanceof Error ? err.message : String(err)}`, { kind: "error" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <M.Root>
      <M.Trigger
        disabled={disabled || busy}
        aria-label="Model for this conversation"
        data-testid="model-picker"
        className="flex h-7 max-w-72 items-center gap-1.5 rounded-lg px-2 text-[12.5px] font-medium text-fg-muted transition-colors outline-none hover:bg-surface-2 hover:text-fg disabled:opacity-50 data-[state=open]:bg-surface-2 data-[state=open]:text-fg"
      >
        <Icon size={13} className="shrink-0" aria-hidden />
        <span className="truncate">{instead ? `${instead} answers (private data)` : (option?.label ?? current)}</span>
        <ChevronDown size={12} className="shrink-0 opacity-60" aria-hidden />
      </M.Trigger>
      <M.Portal>
        <M.Content side="top" align="start" sideOffset={8} className="z-50 w-80 animate-scale-in rounded-xl border border-border-strong bg-surface-1 p-1 shadow-[var(--shadow-pop)]">
          <M.Label className="px-2.5 pt-2 pb-1.5 text-[12px] font-medium text-fg-subtle">Model for this conversation</M.Label>
          {instead && (
            <p className="px-2.5 pb-2 text-[12.5px] leading-snug text-fg-muted">
              This chat has read your own data, so {instead} on this computer answers here. A new chat starts with {option?.label} again.
            </p>
          )}
          {models.map((m) => (
            <M.Item
              key={m.id}
              disabled={!m.available}
              onSelect={() => void pick(m.id)}
              className="flex cursor-default items-start gap-2.5 rounded-lg px-2.5 py-2 outline-none data-[disabled]:opacity-45 data-[highlighted]:bg-surface-2"
            >
              <span className="mt-0.5 text-fg-muted">{m.local ? <Cpu size={13} /> : <Cloud size={13} />}</span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5 text-[13px] font-medium text-fg">
                  <span className="truncate">{m.label}</span>
                  {m.local && <span className="rounded bg-ok-soft px-1 text-[11.5px] font-medium text-ok">free</span>}
                </span>
                <span className="block text-[12.5px] leading-snug text-fg-subtle">
                  {!m.available && m.reason
                    ? m.reason
                    : m.local
                      ? "Runs on this computer; your data stays here."
                      : m.private_model
                        ? `Hosted: messages go to the provider. Once a chat reads your mail, calendar, notes or files, ${m.private_model} on this computer answers instead (slower). Uploads still go to the provider.`
                        : "Hosted: paid per use; messages and tool results go to the provider."}
                </span>
              </span>
              {m.id === current && <Check size={13} className="mt-0.5 text-accent-fg" aria-label="selected" />}
            </M.Item>
          ))}
        </M.Content>
      </M.Portal>
    </M.Root>
  );
}

/** The model new conversations start with: the last one picked, if still available. */
export function preferredModel(models: ModelOption[], defaultId: string | null): string | null {
  const saved = localStorage.getItem(MODEL_PREF_KEY);
  const ok = models.find((m) => m.id === saved && m.available);
  return ok && ok.id !== defaultId ? ok.id : null;
}
