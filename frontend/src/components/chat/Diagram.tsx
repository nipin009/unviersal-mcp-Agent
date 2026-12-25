import { Code, Download, Maximize2 } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";
import { IconButton } from "../ui";
import { CodeBlock } from "./CodeBlock";

let count = 0;

const watchTheme = (changed: () => void) => {
  const seen = new MutationObserver(changed);
  seen.observe(document.documentElement, { attributeFilter: ["data-theme"] });
  return () => seen.disconnect();
};
const isDark = () => document.documentElement.dataset.theme === "dark";

/** Mermaid code as an SVG document. The library loads on the first diagram only. */
async function draw(code: string, dark: boolean): Promise<string> {
  const { default: mermaid } = await import("mermaid");
  const css = getComputedStyle(document.documentElement);
  const c = (name: string) => css.getPropertyValue(`--c-${name}`).trim();
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    suppressErrorRendering: true,
    theme: "base",
    // The drawing is an <img>, which can't use the page's web fonts; Mermaid measures Verdana itself.
    fontFamily: "Verdana, Arial, sans-serif",
    themeVariables: {
      darkMode: dark,
      background: c("surface-1"),
      primaryColor: c("surface-2"),
      primaryTextColor: c("fg"),
      primaryBorderColor: c("fg-subtle"),
      secondaryColor: c("accent-soft"),
      tertiaryColor: c("surface-1"),
      lineColor: c("accent"),
      textColor: c("fg"),
      fontSize: "15px",
    },
  });
  const { svg } = await mermaid.render(`diagram-${++count}`, code);
  const doc = new DOMParser().parseFromString(svg, "text/html").querySelector("svg");
  if (!doc) throw new Error("no drawing");
  const [, , w, h] = (doc.getAttribute("viewBox") ?? "").split(/[\s,]+/).map(Number);
  if (w && h) {
    doc.setAttribute("width", String(Math.ceil(w)));
    doc.setAttribute("height", String(Math.ceil(h)));
  }
  return new XMLSerializer().serializeToString(doc);
}

/** A ```mermaid block, drawn. Shown as an <img>: whatever the code holds, the drawing can't run
 * scripts or load anything from the internet. Code that can't be drawn is shown as code. */
export function Diagram({ code }: { code: string }) {
  const dark = useSyncExternalStore(watchTheme, isDark);
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);
  const [asCode, setAsCode] = useState(false);

  useEffect(() => {
    let alive = true;
    let late: ReturnType<typeof setTimeout> | undefined;
    setFailed(false);
    // While the answer streams, the code is incomplete: wait for a pause, and call it failed
    // only when nothing more has come for a while.
    const timer = setTimeout(() => {
      draw(code, dark)
        .then((svg) => alive && setUrl(URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }))))
        .catch(() => {
          if (alive) late = setTimeout(() => setFailed(true), 1200);
        });
    }, 200);
    return () => {
      alive = false;
      clearTimeout(timer);
      clearTimeout(late);
    };
  }, [code, dark]);
  useEffect(() => () => (url ? URL.revokeObjectURL(url) : undefined), [url]);

  if (failed) return <CodeBlock code={code} lang="mermaid" />;
  if (!url) return <div className="skeleton h-56 w-full rounded-xl" aria-label="Drawing the diagram" data-testid="diagram-loading" />;
  return (
    <div className="space-y-2">
      <figure className="relative rounded-2xl bg-surface-1 px-4 pt-12 pb-5" data-testid="diagram">
        <img src={url} alt="Diagram" className="diagram mx-auto" />
        <div className="absolute top-1.5 right-1.5 flex">
          <IconButton label={asCode ? "Hide code" : "Show code"} size="sm" onClick={() => setAsCode(!asCode)}>
            <Code size={13} />
          </IconButton>
          <IconButton label="Open full size" size="sm" onClick={() => window.open(url, "_blank", "noopener")}>
            <Maximize2 size={13} />
          </IconButton>
          <IconButton
            label="Download diagram"
            size="sm"
            onClick={() => {
              const a = document.createElement("a");
              a.href = url;
              a.download = "diagram.svg";
              a.click();
            }}
          >
            <Download size={13} />
          </IconButton>
        </div>
      </figure>
      {asCode && <CodeBlock code={code} lang="mermaid" />}
    </div>
  );
}
