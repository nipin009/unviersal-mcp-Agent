import { useEffect, useState } from "react";
import { CopyButton } from "./CopyButton";
import { highlight, normalizeLang } from "./highlight";

/** A fenced code block: language, copy button, and highlighting once the text settles. */
export function CodeBlock({ code, lang }: { code: string; lang?: string }) {
  const [html, setHtml] = useState<string | null>(null);
  const known = normalizeLang(lang);

  useEffect(() => {
    if (!known) return;
    let alive = true;
    // While an answer streams the code changes every frame: wait for a pause first.
    const timer = setTimeout(() => {
      highlight(code, known)
        .then((h) => alive && setHtml(h))
        .catch(() => undefined);
    }, 120);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [code, known]);

  return (
    <div className="group/code overflow-hidden rounded-xl border border-border bg-surface-1" data-testid="code-block">
      <div className="flex h-9 items-center justify-between border-b border-border bg-surface-2/60 pr-1.5 pl-3.5">
        <span className="font-mono text-[11.5px] text-fg-subtle">{lang || "text"}</span>
        <CopyButton text={code} label="Copy code" />
      </div>
      {html ? (
        <div className="shiki-wrap overflow-x-auto px-4 py-3 font-mono text-[13px] leading-[1.6]" dangerouslySetInnerHTML={{ __html: html }} />
      ) : (
        <pre className="overflow-x-auto px-4 py-3 font-mono text-[13px] leading-[1.6] text-fg">
          <code>{code}</code>
        </pre>
      )}
    </div>
  );
}
