import { Download, Maximize2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { ToolMessage } from "../../api/types";

const IMAGE = /\.(png|jpe?g|webp|gif)$/i;

/** Files a turn's tools made or returned: charts and spreadsheets from the reports server
 * (a JSON result with a `path`) and images any tool returned (saved by the backend). */
export function outputsOf(results: ToolMessage[]): string[] {
  const out: string[] = [];
  for (const r of results) {
    if (r.status !== "success") continue;
    if (r.name.startsWith("reports__")) {
      try {
        const parsed: unknown = JSON.parse(r.content);
        const path = parsed && typeof parsed === "object" ? (parsed as { path?: unknown }).path : undefined;
        if (typeof path === "string") out.push(path);
      } catch {
        /* not JSON: nothing to show */
      }
    }
    out.push(...(r.images ?? []));
  }
  return [...new Set(out)];
}

/** The turn's outputs, shown in the answer: images and charts inline, other files to download. */
export function Outputs({ paths }: { paths: string[] }) {
  if (!paths.length) return null;
  const images = paths.filter((p) => IMAGE.test(p));
  const files = paths.filter((p) => !IMAGE.test(p));
  return (
    <div className="space-y-3" data-testid="turn-outputs">
      {images.map((p) => (
        <ImageOutput key={p} path={p} />
      ))}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {files.map((p) => (
            <FileOutput key={p} path={p} />
          ))}
        </div>
      )}
    </div>
  );
}

const nameOf = (path: string) => path.split("/").pop() ?? path;

/** Fetches a report file (the API needs the auth header, so no plain <img src>). */
function useFileUrl(path: string) {
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let revoked = false;
    let objectUrl: string | undefined;
    api
      .reportFile(path)
      .then((u) => {
        if (revoked) URL.revokeObjectURL(u);
        else setUrl((objectUrl = u));
      })
      .catch(() => setFailed(true));
    return () => {
      revoked = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path]);
  return { url, failed };
}

function save(url: string, name: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
}

function ImageOutput({ path }: { path: string }) {
  const { url, failed } = useFileUrl(path);
  const name = nameOf(path);
  if (failed) return <p className="text-[12px] text-fg-subtle">Image {name} is no longer available.</p>;
  if (!url) return <div className="skeleton h-56 w-full max-w-lg" data-testid="report-preview" />;
  return (
    <figure className="group relative w-fit max-w-full animate-fade-in" data-testid="report-preview">
      <img src={url} alt={name} className="max-h-[32rem] max-w-full rounded-xl border border-border bg-white" />
      <div className="absolute top-2 right-2 flex gap-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
        <button
          type="button"
          aria-label="Open full size"
          title="Open full size"
          onClick={() => window.open(url, "_blank", "noopener")}
          className="flex size-7 items-center justify-center rounded-md border border-border bg-surface-1/90 text-fg-subtle hover:text-fg"
        >
          <Maximize2 size={13} />
        </button>
        <button
          type="button"
          aria-label={`Download ${name}`}
          title="Download"
          onClick={() => save(url, name)}
          className="flex size-7 items-center justify-center rounded-md border border-border bg-surface-1/90 text-fg-subtle hover:text-fg"
        >
          <Download size={13} />
        </button>
      </div>
    </figure>
  );
}

function FileOutput({ path }: { path: string }) {
  const [failed, setFailed] = useState(false);
  const name = nameOf(path);
  const ext = name.includes(".") ? name.slice(name.lastIndexOf(".") + 1).toUpperCase() : "FILE";
  const download = async () => {
    try {
      const u = await api.reportFile(path);
      save(u, name);
      setTimeout(() => URL.revokeObjectURL(u), 10_000);
    } catch {
      setFailed(true);
    }
  };
  return (
    <button
      type="button"
      onClick={download}
      data-testid="report-preview"
      className="flex items-center gap-2.5 rounded-lg border border-border bg-surface-2 py-1.5 pr-3 pl-1.5 text-left transition-colors hover:border-border-strong"
    >
      <span className="flex size-8 items-center justify-center rounded-md bg-accent-soft font-mono text-[9.5px] font-semibold text-accent-fg">{ext}</span>
      <span>
        <span className="block text-[12.5px] font-medium text-fg">{name}</span>
        <span className={`block text-[11px] ${failed ? "text-danger" : "text-fg-subtle"}`}>{failed ? "File not available" : "Download"}</span>
      </span>
      <Download size={14} className="ml-2 text-fg-subtle" />
    </button>
  );
}
