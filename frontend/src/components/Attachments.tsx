import { AlertCircle, FileText, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { DocumentInfo } from "../api/types";
import { Spinner } from "./ui";

/** PDFs attached to a conversation: upload, indexing progress, remove. */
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
      if (f.type !== "application/pdf" && !f.name.toLowerCase().endsWith(".pdf")) {
        setError(`${f.name}: only PDF files are supported`);
        continue;
      }
      try {
        const doc = await api.uploadDocument(f, threadId);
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
          ) : (
            <FileText size={14} className="text-indigo-600" aria-hidden />
          )}
          <div className="min-w-0">
            <div className="truncate font-medium">{d.filename}</div>
            <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
              {d.status === "processing"
                ? "Reading and indexing…"
                : d.status === "error"
                  ? (d.error ?? "failed")
                  : `${d.pages} page${d.pages === 1 ? "" : "s"} · ready to chat`}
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
