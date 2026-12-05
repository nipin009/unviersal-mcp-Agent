import { Cloud, Cpu } from "lucide-react";
import { useState } from "react";
import type { ModelOption } from "../api/types";

export const MODEL_PREF_KEY = "nexus.model";

/** Model for this conversation: the free local model or a hosted one (e.g. Gemini). Options
 * that can't be used yet (no API key) are listed but disabled, with the reason. */
export function ModelPicker({
  models,
  defaultId,
  value,
  disabled,
  onChange,
}: {
  models: ModelOption[];
  defaultId: string | null;
  value: string | null; // null = the default model
  disabled: boolean;
  onChange: (id: string | null) => Promise<void>;
}) {
  const [error, setError] = useState<string | null>(null);
  const current = value ?? defaultId;
  const option = models.find((m) => m.id === current);
  if (models.length < 2 || !current) return null;
  const Icon = option?.local ? Cpu : Cloud;
  return (
    <div className="flex items-center gap-1.5" data-testid="model-picker">
      <Icon size={14} className="text-zinc-400" aria-hidden />
      <select
        aria-label="Model for this conversation"
        className="max-w-72 rounded-lg border border-zinc-200 bg-transparent px-2 py-1 text-xs dark:border-zinc-700"
        value={current}
        disabled={disabled}
        title={
          option?.local
            ? "Runs on this computer: free, and your data stays here."
            : "Hosted model: paid per use; messages, tool results and document passages are sent to the provider."
        }
        onChange={async (e) => {
          const id = e.target.value;
          setError(null);
          try {
            await onChange(id === defaultId ? null : id);
            localStorage.setItem(MODEL_PREF_KEY, id);
          } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
          }
        }}
      >
        {models.map((m) => (
          <option key={m.id} value={m.id} disabled={!m.available} title={m.reason ?? undefined}>
            {m.label}
            {m.local ? " (free)" : ""}
            {!m.available && m.reason ? ` (${m.reason})` : ""}
          </option>
        ))}
      </select>
      {error && <span className="text-xs text-red-700 dark:text-red-400">{error}</span>}
    </div>
  );
}

/** The model new conversations start with: the last one picked, if still available. */
export function preferredModel(models: ModelOption[], defaultId: string | null): string | null {
  const saved = localStorage.getItem(MODEL_PREF_KEY);
  const ok = models.find((m) => m.id === saved && m.available);
  return ok && ok.id !== defaultId ? ok.id : null;
}
