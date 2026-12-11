import { ExternalLink } from "lucide-react";
import { useState } from "react";
import type { ApprovalDecision, ApprovalRequestItem, InputAnswer, InputField, InputPrompt } from "../api/types";
import { Markdown } from "./chat/Markdown";
import { Button, splitToolName } from "./ui";

const NEGATIVE = /deny|decline|reject|cancel|don't|do not|\bno\b/i;

interface Choice {
  value: string;
  label: string;
}

function choicesOf(field: InputField): Choice[] {
  if (field.oneOf?.length) return field.oneOf.map((o) => ({ value: o.const, label: o.title ?? o.const }));
  return (field.enum ?? []).map((v, i) => ({ value: v, label: field.enumNames?.[i] ?? v }));
}

/** A form with a single multiple-choice field is shown as one button per choice. */
function singleChoice(prompt: InputPrompt): { name: string; choices: Choice[] } | null {
  const props = Object.entries(prompt.schema?.properties ?? {});
  const only = props.length === 1 ? props[0] : undefined;
  if (prompt.mode !== "form" || !only) return null;
  const [name, field] = only;
  const choices = choicesOf(field);
  return choices.length ? { name, choices } : null;
}

/** The server's own confirmation request (MCP form elicitation), e.g. Google before it
 * releases mail from other senders. Shows the server's message and its choices verbatim. */
export function InputRequestItem({
  item,
  decided,
  onDecide,
}: {
  item: ApprovalRequestItem;
  decided: ApprovalDecision | undefined;
  onDecide: (d: ApprovalDecision) => void;
}) {
  const prompts = item.prompts ?? [];
  const [answers, setAnswers] = useState<Record<string, InputAnswer>>({});
  const [picked, setPicked] = useState<string[]>([]);
  const { server, tool } = splitToolName(item.tool);

  function answer(key: string, a: InputAnswer, label: string) {
    const next = { ...answers, [key]: a };
    setAnswers(next);
    setPicked((p) => [...p, label]);
    if (prompts.every((p) => next[p.key])) onDecide({ decision: "approve", inputs: next });
  }

  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{item.title ?? tool}</span>
        <span className="text-xs text-zinc-500">{server || item.server} asks you to confirm</span>
      </div>
      {prompts.length === 0 && <p className="mt-2 text-sm text-zinc-600">The server asked for input this app can't show.</p>}
      {prompts.map((p) => (
        <div key={p.key} className="mt-2 text-sm">
          <Markdown text={p.message} />
          {decided || answers[p.key] ? null : (
            <PromptControls prompt={p} onAnswer={(a, label) => answer(p.key, a, label)} />
          )}
        </div>
      ))}
      {(decided || picked.length > 0) && (
        <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">
          Answer: {picked.join(", ") || (decided?.decision === "reject" ? "declined" : "sent")}
        </p>
      )}
    </div>
  );
}

function PromptControls({ prompt, onAnswer }: { prompt: InputPrompt; onAnswer: (a: InputAnswer, label: string) => void }) {
  const choice = singleChoice(prompt);
  if (prompt.mode === "url") {
    const safe = prompt.url && /^https?:\/\//i.test(prompt.url) ? prompt.url : null;
    return (
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {safe && (
          <a className="inline-flex items-center gap-1 text-indigo-600 underline" href={safe} target="_blank" rel="noopener noreferrer">
            Open page <ExternalLink size={14} />
          </a>
        )}
        <Button variant="primary" onClick={() => onAnswer({ action: "accept" }, "done")}>
          I've done it
        </Button>
        <Button variant="ghost" onClick={() => onAnswer({ action: "decline" }, "declined")}>
          Cancel
        </Button>
      </div>
    );
  }
  if (choice) {
    const firstPositive = choice.choices.find((c) => !NEGATIVE.test(`${c.value} ${c.label}`));
    return (
      <div className="mt-2 flex flex-wrap gap-2">
        {choice.choices.map((c) => (
          <Button
            key={c.value}
            variant={c === firstPositive ? "primary" : NEGATIVE.test(`${c.value} ${c.label}`) ? "ghost" : "secondary"}
            onClick={() => onAnswer({ action: "accept", content: { [choice.name]: c.value } }, c.label)}
          >
            {c.label}
          </Button>
        ))}
      </div>
    );
  }
  return <FormControls prompt={prompt} onAnswer={onAnswer} />;
}

/** Generic flat form: text, number, yes/no and pick-one fields. */
function FormControls({ prompt, onAnswer }: { prompt: InputPrompt; onAnswer: (a: InputAnswer, label: string) => void }) {
  const fields = Object.entries(prompt.schema?.properties ?? {});
  const required = new Set(prompt.schema?.required ?? []);
  const [values, setValues] = useState<Record<string, unknown>>(() =>
    Object.fromEntries(fields.filter(([, f]) => f.default !== undefined).map(([k, f]) => [k, f.default])),
  );
  const missing = fields.some(([k]) => required.has(k) && (values[k] === undefined || values[k] === ""));
  const input = "w-full rounded-md border border-zinc-300 bg-white px-2 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-950";

  return (
    <div className="mt-2 space-y-2">
      {fields.map(([name, f]) => {
        const label = f.title ?? name;
        const set = (v: unknown) => setValues((prev) => ({ ...prev, [name]: v }));
        const choices = choicesOf(f);
        return (
          <label key={name} className="block">
            <span className="text-xs text-zinc-600 dark:text-zinc-400">
              {label}
              {required.has(name) ? " *" : ""}
            </span>
            {f.type === "boolean" ? (
              <input type="checkbox" className="ml-2" checked={Boolean(values[name])} onChange={(e) => set(e.target.checked)} />
            ) : choices.length ? (
              <select className={input} value={String(values[name] ?? "")} onChange={(e) => set(e.target.value)}>
                <option value="" disabled>
                  Choose…
                </option>
                {choices.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            ) : (
              <input
                className={input}
                type={f.type === "number" || f.type === "integer" ? "number" : "text"}
                value={String(values[name] ?? "")}
                onChange={(e) =>
                  set(f.type === "number" || f.type === "integer" ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)
                }
              />
            )}
            {f.description && <span className="text-xs text-zinc-500">{f.description}</span>}
          </label>
        );
      })}
      <div className="flex gap-2">
        <Button variant="primary" disabled={missing} onClick={() => onAnswer({ action: "accept", content: values }, "submitted")}>
          Submit
        </Button>
        <Button variant="ghost" onClick={() => onAnswer({ action: "decline" }, "declined")}>
          Decline
        </Button>
      </div>
    </div>
  );
}
