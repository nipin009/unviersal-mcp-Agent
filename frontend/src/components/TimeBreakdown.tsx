/** Where the agent's time went: a single stacked bar (model loading, prompt reading, answer
 * writing, tools, other model overhead) with a labelled legend and a one-line diagnosis.
 * Colors: categorical slots 1-4 of the validated reference palette, light and dark steps;
 * "other" is neutral. Each segment is also named with its time and share in the legend. */
const SEGMENTS = [
  { key: "load", label: "Loading the model", light: "#257de0", dark: "#338ced" },
  { key: "prompt", label: "Reading the prompt", light: "#f47230", dark: "#e76624" },
  { key: "gen", label: "Writing the answer", light: "#00b894", dark: "#00a888" },
  { key: "tools", label: "Running tools", light: "#f2a600", dark: "#d28e05" },
  { key: "other", label: "Other model overhead", light: "#a1a1aa", dark: "#71717a" },
] as const;

type Key = (typeof SEGMENTS)[number]["key"];

const fmt = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60_000).toFixed(1)} min`);

export function TimeBreakdown({
  load,
  prompt,
  gen,
  tools,
  llm,
  inputTokens,
  llmCalls,
}: {
  load: number;
  prompt: number;
  gen: number;
  tools: number;
  llm: number;
  inputTokens: number;
  llmCalls: number;
}) {
  const values: Record<Key, number> = { load, prompt, gen, tools, other: Math.max(0, llm - load - prompt - gen) };
  const total = Object.values(values).reduce((a, b) => a + b, 0);
  if (!total || (!load && !prompt && !gen))
    return <p className="text-sm text-zinc-500">No runs with timing details yet. They are recorded for local Ollama models.</p>;
  const share = (k: Key) => values[k] / total;
  const avgPrompt = llmCalls ? Math.round(inputTokens / llmCalls) : 0;
  const advice =
    share("load") > 0.15
      ? "The model is often loaded from disk. Keep it loaded (NEXUS_OLLAMA_KEEP_ALIVE_S) and give Ollama enough free memory."
      : share("prompt") > 0.45
        ? `Most time goes into reading prompts (about ${avgPrompt.toLocaleString()} tokens per model call). Long conversations cost more on every message: start a new chat for a new topic.`
        : share("gen") > 0.45
          ? "Most time goes into writing answers. A smaller or faster model, or shorter answers, would help most."
          : share("tools") > 0.35
            ? "Tools take a large share. The slowest servers are listed under tool reliability."
            : "Time is spread evenly across loading, reading, writing and tools.";
  return (
    <div className="space-y-2" data-testid="time-breakdown">
      <div className="flex h-4 w-full gap-[2px] overflow-hidden rounded" role="img" aria-label={SEGMENTS.map((s) => `${s.label} ${Math.round(share(s.key) * 100)}%`).join(", ")}>
        {SEGMENTS.filter((s) => values[s.key] > 0).map((s) => (
          <div
            key={s.key}
            className="h-full first:rounded-l last:rounded-r bg-[var(--seg)] dark:bg-[var(--seg-dark)]"
            style={{ width: `${share(s.key) * 100}%`, minWidth: 2, ["--seg" as string]: s.light, ["--seg-dark" as string]: s.dark }}
            title={`${s.label}: ${fmt(values[s.key])} (${Math.round(share(s.key) * 100)}%)`}
          />
        ))}
      </div>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-600 dark:text-zinc-400">
        {SEGMENTS.filter((s) => values[s.key] > 0).map((s) => (
          <li key={s.key} className="flex items-center gap-1.5">
            <span className="inline-block size-2.5 rounded-sm bg-[var(--seg)] dark:bg-[var(--seg-dark)]" style={{ ["--seg" as string]: s.light, ["--seg-dark" as string]: s.dark }} aria-hidden />
            {s.label} <span className="tabular-nums text-zinc-900 dark:text-zinc-100">{fmt(values[s.key])}</span>
            <span className="tabular-nums">({Math.round(share(s.key) * 100)}%)</span>
          </li>
        ))}
      </ul>
      <p className="text-xs text-zinc-600 dark:text-zinc-400">{advice}</p>
    </div>
  );
}
