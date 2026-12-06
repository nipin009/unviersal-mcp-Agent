import { AlertCircle, FileSpreadsheet, FileText, Image as ImageIcon, Presentation, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { DocumentInfo } from "../api/types";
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
  if (!docs.length && !error) return null;
  return (
    <div className="flex flex-wrap gap-2 px-1" data-testid="attachments">
      {docs.map((d) => (
        <div
          key={d.id}
          data-testid="attachment"
          data-status={d.status}
          title={d.error ?? d.filename}
          className={`flex max-w-xs items-center gap-2 rounded-lg border px-2 py-1.5 text-xs ${
            d.status === "error"
              ? "border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300"
              : "border-zinc-200 bg-white dark:border-zinc-700 dark:bg-zinc-900"
          }`}
        >
          {d.status === "processing" ? (
            <Spinner />
          ) : d.status === "error" ? (
            <AlertCircle size={14} aria-hidden />
          ) : d.kind === "image" ? (
            <Thumbnail id={d.id} name={d.filename} />
          ) : (
            <KindIcon kind={d.kind} />
          )}
          <div className="min-w-0">
            <div className="truncate font-medium">{d.filename}</div>
            <div className="text-[11px] text-zinc-500 dark:text-zinc-400" title={d.notes ?? undefined}>
              {d.status === "processing"
                ? d.kind === "image"
                  ? "Looking at the picture…"
                  : "Reading and indexing…"
                : d.status === "error"
                  ? (d.error ?? "failed")
                  : `${sizeLabel(d)} · ready to chat${d.notes ? " · ⓘ" : ""}`}
            </div>
          </div>
          <button
            type="button"
            className="rounded p-0.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800"
            onClick={() => onRemove(d.id)}
            aria-label={`Remove ${d.filename}`}
          >
            <X size={12} />
          </button>
        </div>
      ))}
      {error && (
        <button type="button" onClick={onDismissError} className="text-left text-xs text-red-700 dark:text-red-400">
          {error} (dismiss)
        </button>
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

function sizeLabel(d: DocumentInfo): string {
  const kind = KIND[d.kind] ?? d.kind;
  if (d.unit === "image" || (d.unit === "part" && d.pages === 1)) return kind;
  return `${kind}, ${d.pages} ${d.unit}${d.pages === 1 ? "" : "s"}`;
}

function KindIcon({ kind }: { kind: DocumentInfo["kind"] }) {
  const cls = "shrink-0 text-indigo-600";
  if (kind === "xlsx") return <FileSpreadsheet size={14} className={cls} aria-hidden />;
  if (kind === "pptx") return <Presentation size={14} className={cls} aria-hidden />;
  return <FileText size={14} className={cls} aria-hidden />;
}

/** A small preview of an uploaded picture (fetched with the session's token). */
function Thumbnail({ id, name }: { id: string; name: string }) {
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
  if (!url) return <ImageIcon size={14} className="shrink-0 text-indigo-600" aria-hidden />;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" title={`Open ${name}`}>
      <img src={url} alt={name} className="h-9 w-9 shrink-0 rounded object-cover" />
    </a>
  );
}
