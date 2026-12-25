import { AlertCircle, FileSpreadsheet, FileText, Image as ImageIcon, Presentation, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { DocumentInfo } from "../api/types";
import { useDocumentOpener } from "./DocumentOpener";
import { Spinner } from "./ui";

/** What can be attached: PDFs, pictures, Office files and text (the server checks the content). */
const EXTENSIONS = [
  ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".gif", ".bmp", ".tif", ".tiff",
  ".docx", ".pptx", ".xlsx", ".txt", ".md", ".csv", ".tsv", ".json", ".html", ".htm", ".xml",
  ".log", ".yaml", ".yml", ".py", ".js", ".ts", ".tsx", ".java", ".go", ".rs", ".sql", ".sh",
];
export const ACCEPT = ["image/*", "application/pdf", "text/*", ...EXTENSIONS].join(",");
const OLD_OFFICE: Record<string, string> = { ".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx" };

function precheck(f: File): string | null {
  const ext = f.name.includes(".") ? f.name.slice(f.name.lastIndexOf(".")).toLowerCase() : "";
  if (OLD_OFFICE[ext]) return `old ${ext} files aren't supported: save it as ${OLD_OFFICE[ext]} first`;
  if (f.type.startsWith("video/") || f.type.startsWith("audio/")) return "videos and audio aren't supported";
  return null; // anything else: the server decides from the content
}

/** Files attached to a conversation: upload, indexing progress, remove. */
export function useAttachments(threadId: string) {
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      setDocs(await api.documents(threadId));
    } catch {
      /* documents may be disabled on the server */
    }
  }, [threadId]);

  useEffect(() => {
    void load();
  }, [load]);

  // Poll while something is being indexed.
  const processing = docs.some((d) => d.status === "processing");
  useEffect(() => {
    if (!processing) return;
    timer.current = window.setInterval(() => void load(), 1500);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [processing, load]);

  async function upload(files: FileList | File[]) {
    setError(null);
    for (const f of Array.from(files)) {
      const problem = precheck(f);
      if (problem) {
        setError(`${f.name}: ${problem}`);
        continue;
      }
      // Pasted screenshots arrive as "image.png": give them a recognizable, unique name.
      const named = f.name === "image.png" && f.type === "image/png" ? new File([f], `pasted-${stamp()}.png`, { type: f.type }) : f;
      try {
        const doc = await api.uploadDocument(named, threadId);
        setDocs((d) => [doc, ...d]);
      } catch (e) {
        setError(`${f.name}: ${e instanceof Error ? e.message : String(e)}`);
      }
    }
  }

  async function remove(id: string) {
    try {
      await api.deleteDocument(id);
      setDocs((d) => d.filter((x) => x.id !== id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return { docs, error, processing, upload, remove, clearError: () => setError(null) };
}

export function AttachmentBar({
  docs,
  error,
  onRemove,
  onDismissError,
}: {
  docs: DocumentInfo[];
  error: string | null;
  onRemove: (id: string) => void;
  onDismissError: () => void;
}) {
  const opener = useDocumentOpener();
  if (!docs.length && !error) return null;
  return (
    <div className="flex flex-wrap gap-2 px-3 pt-3" data-testid="attachments">
      {opener.viewer}
      {docs.map((d) => (
        <div
          key={d.id}
          data-testid="attachment"
          data-status={d.status}
          title={d.error ?? d.notes ?? d.filename}
          className={`group/chip relative flex max-w-[260px] animate-scale-in items-center gap-2.5 rounded-xl border py-1.5 pr-2 pl-1.5 text-[12.5px] ${
            d.status === "error" ? "border-danger/30 bg-danger-soft" : "border-border bg-surface-2"
          }`}
        >
          <span className="flex size-8 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-surface-1 ring-1 ring-border">
            {d.status === "processing" ? (
              <Spinner className="text-accent-fg" />
            ) : d.status === "error" ? (
              <AlertCircle size={13} className="text-danger" aria-hidden />
            ) : d.kind === "image" ? (
              <Thumbnail id={d.id} name={d.filename} />
            ) : (
              <button type="button" className="flex size-full items-center justify-center" onClick={() => void opener.open(d)} aria-label={`Open ${d.filename}`}>
                <KindIcon kind={d.kind} />
              </button>
            )}
          </span>
          <div className="min-w-0 flex-1">
            {d.status === "ready" ? (
              <button type="button" onClick={() => void opener.open(d)} className="block max-w-full truncate text-left text-[12.5px] font-medium text-fg hover:text-accent-fg hover:underline" title={`Open ${d.filename}`}>
                {d.filename}
              </button>
            ) : (
              <div className="truncate text-[12.5px] font-medium text-fg">{d.filename}</div>
            )}
            <div className={`truncate text-[12px] ${d.status === "error" ? "text-danger" : "text-fg-subtle"}`}>
              {d.status === "processing" ? (
                <span className="text-shimmer">{d.kind === "image" ? "Looking at the picture…" : "Reading and indexing…"}</span>
              ) : d.status === "error" ? (
                (d.error ?? "failed")
              ) : (
                `${sizeLabel(d)} · ready to chat${d.notes ? " · ⓘ" : ""}`
              )}
            </div>
          </div>
          <button
            type="button"
            className="flex size-5 shrink-0 items-center justify-center rounded-full text-fg-subtle transition-colors hover:bg-surface-3 hover:text-fg"
            onClick={() => onRemove(d.id)}
            aria-label={`Remove ${d.filename}`}
          >
            <X size={12} />
          </button>
        </div>
      ))}
      {error && (
        <div className="flex w-full items-center gap-2 rounded-lg bg-danger-soft px-2.5 py-1.5 text-[12.5px] text-danger" role="alert">
          <AlertCircle size={12} className="shrink-0" />
          <span className="min-w-0 flex-1">{error}</span>
          <button type="button" onClick={onDismissError} className="shrink-0 font-medium hover:underline">
            Dismiss
          </button>
        </div>
      )}
    </div>
  );
}

function stamp(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

const KIND: Record<DocumentInfo["kind"], string> = {
  pdf: "PDF",
  image: "picture",
  docx: "Word",
  pptx: "PowerPoint",
  xlsx: "Excel",
  text: "text",
};

export function sizeLabel(d: DocumentInfo): string {
  const kind = KIND[d.kind] ?? d.kind;
  if (d.unit === "image" || (d.unit === "part" && d.pages === 1)) return kind;
  return `${kind}, ${d.pages} ${d.unit}${d.pages === 1 ? "" : "s"}`;
}

export function KindIcon({ kind }: { kind: DocumentInfo["kind"] }) {
  const cls = "shrink-0 text-accent-fg";
  if (kind === "xlsx") return <FileSpreadsheet size={13} className={cls} aria-hidden />;
  if (kind === "pptx") return <Presentation size={13} className={cls} aria-hidden />;
  return <FileText size={13} className={cls} aria-hidden />;
}

/** A small preview of an uploaded picture (fetched with the session's token). */
export function Thumbnail({ id, name }: { id: string; name: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    api
      .documentImage(id)
      .then((u) => {
        made = u;
        if (alive) setUrl(u);
        else URL.revokeObjectURL(u);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [id]);
  if (!url) return <ImageIcon size={13} className="shrink-0 text-accent-fg" aria-hidden />;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" title={`Open ${name}`} className="size-full">
      <img src={url} alt={name} className="size-full object-cover" />
    </a>
  );
}
