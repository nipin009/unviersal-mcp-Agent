import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { CodeBlock } from "./CodeBlock";
import { Diagram } from "./Diagram";

interface HastNode {
  type: string;
  value?: string;
  tagName?: string;
  properties?: { className?: unknown };
  children?: HastNode[];
}

const textOf = (n: HastNode): string => (n.type === "text" ? (n.value ?? "") : (n.children ?? []).map(textOf).join(""));

const components: Components = {
  a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
  img: ({ node: _node, ...props }) => <img {...props} loading="lazy" referrerPolicy="no-referrer" />,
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
