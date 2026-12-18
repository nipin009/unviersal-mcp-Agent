import { AlertCircle, Download, ExternalLink, FolderOpen, MessageSquare, RefreshCw, Search, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { DocumentInfo, Thread } from "../api/types";
import { KindIcon, sizeLabel, Thumbnail } from "../components/Attachments";
import { opensAs, useDocumentOpener } from "../components/DocumentOpener";
import { MobileMenuButton } from "../components/shell/ShellContext";
import { Badge, Callout, EmptyState, IconButton, Skeleton, Spinner, useConfirm, useToast, type Tone } from "../components/ui";
import { fmtDateTime, fmtNum } from "../lib/format";

type Filter = "all" | "pdf" | "image" | "office" | "text";
const FILTERS: { key: Filter; label: string; kinds: DocumentInfo["kind"][] }[] = [
  { key: "all", label: "All", kinds: [] },
  { key: "pdf", label: "PDFs", kinds: ["pdf"] },
  { key: "image", label: "Pictures", kinds: ["image"] },
  { key: "office", label: "Office", kinds: ["docx", "pptx", "xlsx"] },
  { key: "text", label: "Text", kinds: ["text"] },
];
const STATUS_TONE: Record<DocumentInfo["status"], Tone> = { ready: "ok", processing: "accent", error: "danger" };

function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** Every file the user uploaded: what was stored and indexed for search, where it came from. */
export function FilesView({ threads, onOpenThread }: { threads: Thread[]; onOpenThread: (id: string) => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [docs, setDocs] = useState<DocumentInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const opener = useDocumentOpener();

  const load = useCallback(
    () =>
      api
        .documents()
        .then((d) => {
          setDocs(d);
          setError(null);
        })
        .catch((e: unknown) => {
          setDocs((x) => x ?? []);
          setError(e instanceof Error ? e.message : String(e));
        }),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);

  // Refresh while something is still being read and indexed.
  const processing = (docs ?? []).some((d) => d.status === "processing");
  useEffect(() => {
    if (!processing) return;
    const t = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(t);
  }, [processing, load]);

  const titles = useMemo(() => new Map(threads.map((t) => [t.id, t.title])), [threads]);
  const all = docs ?? [];
  const totals = useMemo(
    () => ({
      files: all.length,
      unique: new Set(all.map((d) => d.filename)).size,
      bytes: all.reduce((s, d) => s + d.size_bytes, 0),
      chunks: all.reduce((s, d) => s + d.chunks, 0),
    }),
    [all],
  );
  const q = query.trim().toLowerCase();
  const kinds = FILTERS.find((f) => f.key === filter)!.kinds;
  const shown = all.filter((d) => (!kinds.length || kinds.includes(d.kind)) && (!q || d.filename.toLowerCase().includes(q)));

  async function remove(d: DocumentInfo) {
    const ok = await confirm({
      title: "Delete this file?",
      description: `"${d.filename}" and its ${d.chunks} indexed passages will be deleted. Nexus can no longer search it.`,
      confirm: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.deleteDocument(d.id);
      setDocs((x) => (x ?? []).filter((y) => y.id !== d.id));
      toast.show("File deleted", { kind: "success" });
    } catch (e) {
      toast.show(e instanceof Error ? e.message : String(e), { kind: "error" });
    }
  }

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" data-testid="files-panel">
      <header className="shrink-0 border-b border-border px-4 py-4 sm:px-6 sm:py-5">
        <div className="flex items-center gap-2">
          <MobileMenuButton />
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-fg">Files</h1>
          <div className="flex-1" />
          <IconButton label="Refresh" size="sm" onClick={() => void load()}>
            <RefreshCw size={14} />
          </IconButton>
        </div>
        <p className="mt-0.5 text-[13px] text-fg-muted">Files you uploaded in chats, stored and indexed so Nexus can search them.</p>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl space-y-5 px-4 py-6 sm:px-6">
          {error && <Callout tone="danger">{error}</Callout>}

          {docs !== null && all.length > 0 && (
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="files-totals">
              <Stat label="Files" value={fmtNum(totals.files)} />
              <Stat label="Different names" value={fmtNum(totals.unique)} />
              <Stat label="Stored" value={bytes(totals.bytes)} />
              <Stat label="Indexed passages" value={fmtNum(totals.chunks)} />
            </dl>
          )}

          {all.length > 0 && (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <div className="relative flex-1">
                <Search size={14} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-fg-subtle" />
                <input
                  className="h-9 w-full rounded-lg border border-border bg-surface-1 pr-3 pl-9 text-[13px] text-fg outline-none placeholder:text-fg-subtle focus:border-accent"
                  placeholder={`Search ${all.length} files by name`}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  aria-label="Search files"
                />
              </div>
              <div className="flex gap-1" role="group" aria-label="Filter by type">
                {FILTERS.map((f) => (
                  <button
                    key={f.key}
                    type="button"
                    aria-pressed={filter === f.key}
                    onClick={() => setFilter(f.key)}
                    className={`h-8 rounded-lg px-2.5 text-[12.5px] transition-colors ${
                      filter === f.key ? "bg-accent-soft font-medium text-accent-fg" : "text-fg-muted hover:bg-surface-2 hover:text-fg"
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {docs === null ? (
            <div className="space-y-2">
              {[0, 1, 2, 3].map((i) => (
                <Skeleton key={i} className="h-16 w-full !rounded-xl" />
              ))}
            </div>
          ) : shown.length === 0 ? (
            all.length ? (
              <p className="py-8 text-center text-[13px] text-fg-subtle">No files match.</p>
            ) : (
              <EmptyState icon={<FolderOpen size={18} />} title="No files yet">
                Attach a PDF, picture, Office or text file in a chat and it shows up here.
              </EmptyState>
            )
          ) : (
            <ul className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-surface-1">
              {shown.map((d) => {
                const thread = d.thread_id ? titles.get(d.thread_id) : undefined;
                return (
                  <li key={d.id} className="group flex items-center gap-3 px-4 py-3 transition-colors hover:bg-surface-2/40" data-testid="file-row">
                    <span className="flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-surface-2 ring-1 ring-border">
                      {d.status === "processing" ? (
                        <Spinner className="text-accent-fg" />
                      ) : d.status === "error" ? (
                        <AlertCircle size={15} className="text-danger" aria-hidden />
                      ) : d.kind === "image" ? (
                        <Thumbnail id={d.id} name={d.filename} />
                      ) : (
                        <button type="button" className="flex size-full items-center justify-center" onClick={() => void opener.open(d)} aria-label={`Open ${d.filename}`}>
                          <KindIcon kind={d.kind} />
                        </button>
                      )}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={d.status !== "ready"}
                          onClick={() => void opener.open(d)}
                          className="truncate text-left text-[14px] font-medium text-fg enabled:hover:text-accent-fg enabled:hover:underline"
                          title={d.status === "ready" ? `${opensAs(d) === "download" ? "Download" : "Open"} ${d.filename}` : d.filename}
                        >
                          {d.filename}
                        </button>
                        {d.status !== "ready" && <Badge tone={STATUS_TONE[d.status]}>{d.status}</Badge>}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[12px] text-fg-subtle">
                        <span>{sizeLabel(d)}</span>
                        <span>· {bytes(d.size_bytes)}</span>
                        <span>· {fmtNum(d.chunks)} passages</span>
                        <span>· {fmtDateTime(d.created_at)}</span>
                        {d.thread_id && (
                          <button
                            type="button"
                            onClick={() => onOpenThread(d.thread_id!)}
                            className="inline-flex max-w-[220px] items-center gap-1 text-fg-muted hover:text-accent-fg hover:underline"
                            title="Open the conversation"
                          >
                            · <MessageSquare size={11} className="shrink-0" />
                            <span className="truncate">{thread ?? "conversation"}</span>
                          </button>
                        )}
                      </div>
                      {(d.error || d.notes) && (
                        <div className={`mt-0.5 truncate text-[11.5px] ${d.error ? "text-danger" : "text-fg-subtle"}`} title={d.error ?? d.notes ?? ""}>
                          {d.error ?? d.notes}
                        </div>
                      )}
                    </div>
                    {d.status === "ready" && (
                      <IconButton label={`${opensAs(d) === "download" ? "Download" : "Open"} ${d.filename}`} size="sm" className="shrink-0" onClick={() => void opener.open(d)}>
                        {opensAs(d) === "download" ? <Download size={13} /> : <ExternalLink size={13} />}
                      </IconButton>
                    )}
                    <IconButton
                      label={`Delete ${d.filename}`}
                      size="sm"
                      className="shrink-0 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 hover:!text-danger"
                      onClick={() => void remove(d)}
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
      {opener.viewer}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-border bg-surface-1 px-3 py-2.5">
      <dt className="text-[11.5px] text-fg-subtle">{label}</dt>
      <dd className="mt-0.5 text-[18px] font-semibold tracking-[-0.01em] text-fg">{value}</dd>
    </div>
  );
}
