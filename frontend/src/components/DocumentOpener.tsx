import { useCallback, useState } from "react";
import { ApiError, api } from "../api/client";
import type { DocumentInfo } from "../api/types";
import { Dialog, Spinner, useToast } from "./ui";

/** Office files can't be shown by the browser: they are downloaded instead. */
const DOWNLOADS: DocumentInfo["kind"][] = ["docx", "pptx", "xlsx"];

export const opensAs = (d: DocumentInfo): "tab" | "download" => (DOWNLOADS.includes(d.kind) ? "download" : "tab");

/**
 * Opening an uploaded file: pictures and PDFs (and text) in a new tab, Office files as a
 * download. Files uploaded before originals were kept open as the text read from them.
 * Render `viewer` once next to whatever calls `open`.
 */
export function useDocumentOpener() {
  const toast = useToast();
  const [text, setText] = useState<{ doc: DocumentInfo; pages: string[] | null } | null>(null);

  const showText = useCallback(
    (doc: DocumentInfo) => {
      setText({ doc, pages: null });
      api
        .documentText(doc.id)
        .then((r) => setText((t) => (t?.doc.id === doc.id ? { doc, pages: r.pages } : t)))
        .catch((e: unknown) => {
          setText(null);
          toast.show(e instanceof Error ? e.message : String(e), { kind: "error" });
        });
    },
    [toast],
  );

  const open = useCallback(
    async (doc: DocumentInfo) => {
      if (doc.status !== "ready") return;
      const download = opensAs(doc) === "download";
      // Opened now, while the click still counts as the user's: after the download a popup
      // blocker would stop it.
      const tab = download ? null : window.open("", "_blank");
      try {
        const url = doc.kind === "image" ? await api.documentImage(doc.id) : await api.documentFile(doc.id);
        if (download) {
          const a = document.createElement("a");
          a.href = url;
          a.download = doc.filename;
          a.click();
        } else if (tab) {
          tab.location.href = url;
        } else {
          window.location.assign(url); // popups blocked: open here
        }
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      } catch (e) {
        tab?.close();
        if (e instanceof ApiError && e.status === 404 && doc.kind !== "image") showText(doc);
        else toast.show(`Couldn't open ${doc.filename}: ${e instanceof Error ? e.message : String(e)}`, { kind: "error" });
      }
    },
    [showText, toast],
  );

  const viewer = (
    <Dialog
      open={text !== null}
      onOpenChange={(o) => !o && setText(null)}
      title={text?.doc.filename ?? ""}
      description="This file was uploaded before Nexus kept originals, so here is the text it read from it."
      width="max-w-3xl"
      testId="document-text"
    >
      <div className="max-h-[65vh] overflow-y-auto rounded-xl border border-border bg-surface-2/40">
        {text?.pages === null ? (
          <div className="flex justify-center py-10">
            <Spinner className="text-fg-subtle" />
          </div>
        ) : (
          text?.pages?.map((p, i) => (
            <section key={i} className="border-b border-border px-4 py-3 last:border-b-0">
              <h3 className="mb-1.5 text-[13.5px] font-medium tracking-wide text-fg-subtle uppercase">
                {text.doc.unit} {i + 1}
              </h3>
              <p className="text-[15px] leading-relaxed whitespace-pre-wrap text-fg">{p}</p>
            </section>
          ))
        )}
      </div>
    </Dialog>
  );

  return { open, viewer };
}
