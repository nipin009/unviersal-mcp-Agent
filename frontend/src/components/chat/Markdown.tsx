import { ImageIcon } from "lucide-react";
import { memo, useState, type ComponentProps } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { CodeBlock } from "./CodeBlock";
import { Diagram } from "./Diagram";
import { hostOf } from "../../lib/pictures";

interface HastNode {
  type: string;
  value?: string;
  tagName?: string;
  properties?: { className?: unknown };
  children?: HastNode[];
}

const textOf = (n: HastNode): string => (n.type === "text" ? (n.value ?? "") : (n.children ?? []).map(textOf).join(""));

/** A picture an answer links to. It is fetched only on click: a hidden instruction in a mail or
 * page could make the answer hold an address with private data in it, and loading the picture
 * would send that address out by itself. */
function RemoteImage({ src, alt, ...props }: ComponentProps<"img">) {
  const [shown, setShown] = useState(false);
  if (typeof src !== "string" || !/^https?:/i.test(src)) return null;
  if (shown) return <img {...props} src={src} alt={alt} loading="lazy" referrerPolicy="no-referrer" />;
  return (
    <button
      type="button"
      title={src}
      onClick={() => setShown(true)}
      className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-border bg-surface-1 px-2 py-1 text-[12.5px] text-fg-muted transition-colors hover:bg-surface-2 hover:text-fg"
    >
      <ImageIcon size={13} className="shrink-0" />
      <span className="truncate">
        Show picture{alt ? `: ${alt}` : ""} ({hostOf(src)})
      </span>
    </button>
  );
}

const components: Components = {
  a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
  img: ({ node: _node, ...props }) => <RemoteImage {...props} />,
  pre: ({ node }) => {
    const code = (node as HastNode | undefined)?.children?.find((c) => c.tagName === "code");
    if (!code) return null;
    const cls = Array.isArray(code.properties?.className) ? (code.properties.className as string[]) : [];
    const lang = cls.find((c) => c.startsWith("language-"))?.slice(9);
    const text = textOf(code).replace(/\n$/, "");
    return lang === "mermaid" ? <Diagram code={text} /> : <CodeBlock code={text} lang={lang} />;
  },
  table: ({ node: _node, ...props }) => (
    <div className="overflow-x-auto rounded-xl border border-border">
      <table {...props} />
    </div>
  ),
};

/** Markdown for answers; memoized so a streaming answer doesn't re-render older messages. */
export const Markdown = memo(function Markdown({ text, className = "" }: { text: string; className?: string }) {
  return (
    <div className={`prose-chat ${className}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
