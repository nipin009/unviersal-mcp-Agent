import { Check } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { serverIcon, serverName } from "../../lib/serverMeta";
import { ThreadRow } from "../chat/Thread";
import { Button } from "../ui";

interface Example {
  tab: string;
  ask: string;
  steps: { server: string; text: string; changed?: boolean }[];
  /** What it wants to change: it waits here for the visitor. */
  approval?: { server: string; ask: string; button: string; done: string };
  answer: string;
  declined?: string;
}

const EXAMPLES: Example[] = [
  {
    tab: "Calendar",
    ask: "Move my 3 pm to Thursday and let Priya know",
    steps: [
      { server: "calendar", text: "Found “Design review”, today at 3:00 pm" },
      { server: "calendar", text: "Thursday at 3:00 pm is free" },
    ],
    approval: { server: "gmail", ask: "Move the review and email Priya?", button: "Approve", done: "Moved the review and emailed Priya" },
    answer: "Done. The design review is now Thursday at 3:00 pm, and Priya has the new time.",
    declined: "Okay, nothing was changed. The review is still today at 3:00 pm.",
  },
  {
    tab: "Files",
    ask: "How much did I spend on travel in March?",
    steps: [
      { server: "laptop", text: "Opened expenses.xlsx in Documents" },
      { server: "analysis", text: "Added up 9 rows marked “Travel”" },
    ],
    answer: "You spent ₹18,420 on travel in March. The train to Jaipur was the largest at ₹6,150.",
  },
  {
    tab: "Web",
    ask: "Which cafés near Connaught Place are open late?",
    steps: [
      { server: "maps", text: "Found 12 cafés within a kilometre" },
      { server: "web-search", text: "Checked their opening hours" },
    ],
    answer: "Three stay open past 11 pm. The closest is a four-minute walk away.",
  },
];

const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A small, made-up run on the sign-in page, built from the same rows as a real one. The
 * visitor can switch examples and answer the approval. */
export function DemoRun({ onExample }: { onExample?: (tab: string) => void }) {
  const [index, setIndex] = useState(0);
  const ex = EXAMPLES[index]!;
  const [step, setStep] = useState(0); // 0 = only the question; steps, then approval, then answer
  const [choice, setChoice] = useState<"yes" | "no" | null>(null);
  const waiting = ex.approval !== undefined && step > ex.steps.length && choice === null;
  const finished = step > ex.steps.length + (ex.approval ? 1 : 0);

  useEffect(() => {
    if (finished || waiting) return;
    const t = setTimeout(() => setStep((s) => s + 1), still() ? 0 : step === 0 ? 900 : 1150);
    return () => clearTimeout(t);
  }, [step, finished, waiting, index]);

  function show(i: number) {
    setIndex(i);
    setStep(0);
    setChoice(null);
    onExample?.(EXAMPLES[i]!.tab);
  }

  const rows: ReactNode[] = ex.steps.slice(0, step).map((s, i) => (
    <ThreadRow key={`${index}-${i}`} icon={serverIcon(s.server)}>
      <Line server={s.server} text={s.text} />
    </ThreadRow>
  ));
  if (!finished && step < ex.steps.length) {
    const next = ex.steps[step]!;
    rows.push(
      <ThreadRow key={`${index}-next`} icon={serverIcon(next.server)} kind="running">
        <p className="text-shimmer py-[3px] text-[13.5px] leading-6 font-medium">Using {serverName(next.server)}…</p>
      </ThreadRow>,
    );
  }
  if (ex.approval && step > ex.steps.length)
    rows.push(
      <ThreadRow key={`${index}-ask`} icon={choice === "yes" ? Check : serverIcon(ex.approval.server)} kind={choice === "yes" ? "changed" : choice === "no" ? "off" : "waiting"}>
        {choice === null ? (
          <div className="py-[3px]">
            <p className="text-[13.5px] leading-6 font-semibold text-fg">{ex.approval.ask}</p>
            <div className="mt-2.5 flex gap-2">
              <Button variant="primary" onClick={() => setChoice("yes")}>
                {ex.approval.button}
              </Button>
              <Button className="!bg-fg/10 hover:!bg-fg/15" onClick={() => setChoice("no")}>Not now</Button>
            </div>
          </div>
        ) : (
          <Line server={ex.approval.server} text={choice === "yes" ? ex.approval.done : "Not sent"} />
        )}
      </ThreadRow>,
    );
  if (finished)
    rows.push(
      <ThreadRow key={`${index}-answer`}>
        <p className="text-[14.5px] leading-[1.45] font-medium text-fg">{choice === "no" ? ex.declined : ex.answer}</p>
      </ThreadRow>,
    );

  return (
    <section aria-label="Example conversation" className="flex h-full flex-col">
      <div className="flex items-center gap-1" role="group" aria-label="Choose an example">
        <span className="mr-2 text-[13px] text-fg-muted">Try an example</span>
        {EXAMPLES.map((e, i) => (
          <button
            key={e.tab}
            type="button"
            aria-pressed={i === index}
            onClick={() => show(i)}
            className={`h-8 rounded-lg px-3 text-[13px] transition-colors ${i === index ? "bg-fg font-semibold text-bg" : "text-fg hover:bg-fg/10"}`}
          >
            {e.tab}
          </button>
        ))}
      </div>
      <div className="mt-9 min-h-[290px] lg:my-auto lg:min-h-[310px] lg:pt-6">
        <p key={index} className="display-type animate-rise-in text-[clamp(19px,1.75vw,25px)] leading-[1.2] text-fg">
          {ex.ask}
        </p>
        <div className="mt-5" aria-live="polite">
          {rows}
        </div>
      </div>
    </section>
  );
}

function Line({ server, text }: { server: string; text: string }) {
  return (
    <p className="py-[3px] text-[13.5px] leading-6 text-fg-muted">
      <strong className="font-semibold text-fg">{serverName(server)}</strong> {text}
    </p>
  );
}
