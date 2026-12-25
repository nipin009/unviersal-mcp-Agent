import { Check, Download, ExternalLink, Maximize2, Plus, QrCode, Smartphone, Star } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Payment, ResultCard, ResultCards, ToolMessage } from "../../api/types";
import { MapCard } from "./MapCard";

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

/** The turn's outputs, shown in the answer: UPI payment cards, images and charts inline, other
 * files to download. */
export function Outputs({ results, onPick }: { results: ToolMessage[]; onPick?: (line: string) => void }) {
  const paths = outputsOf(results);
  const payments = results.filter((r) => r.status === "success" && r.payment).map((r) => r.payment!);
  // Only the last search's cards: earlier ones were usually steps towards it (find the
  // restaurant, then open its menu).
  const cards = results.filter((r) => r.status === "success" && r.cards?.items.length).map((r) => r.cards!).slice(-1);
  // The last map of the turn (a route after looking places up, say).
  const maps = results.filter((r) => r.status === "success" && r.map?.points.length).map((r) => r.map!).slice(-1);
  if (!paths.length && !payments.length && !cards.length && !maps.length) return null;
  const images = paths.filter((p) => IMAGE.test(p));
  const files = paths.filter((p) => !IMAGE.test(p));
  return (
    <div className="space-y-3" data-testid="turn-outputs">
      {maps.map((m, i) => (
        <MapCard key={i} map={m} />
      ))}
      {cards.map((c, i) => (
        <CardGrid key={i} cards={c} onPick={onPick} />
      ))}
      {payments.map((p, i) => (
        <PaymentCard key={`${p.order_id ?? ""}-${i}`} payment={p} />
      ))}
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
    if (!path) return;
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
  if (failed) return <p className="text-[12.5px] text-fg-subtle">Image {name} is no longer available.</p>;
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
          <Maximize2 size={12} />
        </button>
        <button
          type="button"
          aria-label={`Download ${name}`}
          title="Download"
          onClick={() => save(url, name)}
          className="flex size-7 items-center justify-center rounded-md border border-border bg-surface-1/90 text-fg-subtle hover:text-fg"
        >
          <Download size={12} />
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
      <span className="flex size-7 items-center justify-center rounded-md bg-accent-soft font-mono text-[11px] font-semibold text-accent-fg">{ext}</span>
      <span>
        <span className="block text-[12.5px] font-medium text-fg">{name}</span>
        <span className={`block text-[12px] ${failed ? "text-danger" : "text-fg-subtle"}`}>{failed ? "File not available" : "Download"}</span>
      </span>
      <Download size={13} className="ml-2 text-fg-subtle" />
    </button>
  );
}

// Links a payment card may open: UPI and UPI-app schemes, or the server's https page.
const SAFE_LINK = /^(upi|phonepe|paytmmp|tez|gpay|bhim|credpay|intent|https):/i;

function rupees(amount: Payment["amount"]): string | null {
  if (amount === null || amount === undefined || amount === "") return null;
  const n = typeof amount === "number" ? amount : Number(String(amount).replace(/[₹,\s]/g, ""));
  return Number.isFinite(n) ? `₹${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : String(amount);
}

/** A UPI payment waiting for the user: scan the QR with any UPI app, or open one on a phone. */
function PaymentCard({ payment }: { payment: Payment }) {
  const { url, failed } = useFileUrl(payment.qr ?? "");
  const amount = rupees(payment.amount);
  const appLink = SAFE_LINK.test(payment.app_url) ? payment.app_url : null;
  return (
    <div className="w-full max-w-md animate-rise-in overflow-hidden rounded-xl border border-border bg-surface-1" data-testid="payment-card">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <QrCode size={14} className="text-accent-fg" />
        <span className="text-[13.5px] font-semibold text-fg">{amount ? `Pay ${amount} with UPI` : "Pay with UPI"}</span>
        <span className="ml-auto rounded-full bg-warn-soft px-2 py-0.5 text-[12px] font-medium text-warn">Waiting for payment</span>
      </div>
      <div className="space-y-3 px-4 py-4">
        {payment.qr &&
          (url ? (
            <img src={url} alt="UPI payment QR code" className="mx-auto size-56 rounded-lg bg-white p-1" data-testid="payment-qr" />
          ) : failed ? (
            <p className="text-center text-[12.5px] text-fg-subtle">The QR code is not available.</p>
          ) : (
            <div className="skeleton mx-auto size-56" />
          ))}
        <p className="text-center text-[12.5px] text-fg-muted">
          {payment.qr ? "Scan with any UPI app: GPay, PhonePe, Paytm or BHIM." : "Open a UPI app to pay."}
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          {appLink && (
            <a
              href={appLink}
              className="flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-[12.5px] font-medium text-fg hover:border-border-strong"
            >
              <Smartphone size={12} /> Open in UPI app
            </a>
          )}
          {payment.bridge_url && (
            <a
              href={payment.bridge_url}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-[12.5px] font-medium text-fg hover:border-border-strong"
            >
              <ExternalLink size={12} /> Payment page
            </a>
          )}
        </div>
        <p className="text-center text-[12.5px] text-fg-subtle">
          The order is placed only after the payment succeeds. Once you've paid, tell me and I'll check it.
          {payment.order_id != null && <span className="mt-0.5 block font-mono">Order {String(payment.order_id)}</span>}
        </p>
      </div>
    </div>
  );
}

const PICK_HINT: Record<ResultCards["kind"], string> = {
  restaurants: "Click a place to see more",
  dishes: "Click dishes to add them to your message",
  products: "Click products to add them to your message",
};

/** What a search or menu found, as photo cards; clicking one adds it to the message box. */
function CardGrid({ cards, onPick }: { cards: ResultCards; onPick?: (line: string) => void }) {
  const [picked, setPicked] = useState<Set<number>>(new Set());
  return (
    <div className="space-y-2" data-testid="result-cards">
      {onPick && <p className="text-[12.5px] text-fg-subtle">{PICK_HINT[cards.kind]}</p>}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
        {cards.items.map((card, i) => (
          <ResultCardView
            key={`${card.id ?? card.title}-${i}`}
            card={card}
            picked={picked.has(i)}
            onPick={
              onPick
                ? () => {
                    onPick(card.pick);
                    setPicked((s) => new Set(s).add(i));
                  }
                : undefined
            }
          />
        ))}
      </div>
    </div>
  );
}

function VegMark({ veg }: { veg: boolean }) {
  return (
    <span
      title={veg ? "Veg" : "Non-veg"}
      aria-label={veg ? "Veg" : "Non-veg"}
      className={`inline-flex size-3.5 shrink-0 items-center justify-center rounded-[3px] border ${veg ? "border-ok" : "border-danger"}`}
    >
      <span className={`size-1.5 rounded-full ${veg ? "bg-ok" : "bg-danger"}`} />
    </span>
  );
}

function ResultCardView({ card, picked, onPick }: { card: ResultCard; picked: boolean; onPick?: () => void }) {
  const [broken, setBroken] = useState(false);
  const body = (
    <>
      <div className="relative aspect-[4/3] w-full overflow-hidden bg-surface-2">
        {card.image && !broken ? (
          <img
            src={card.image}
            alt={card.title}
            loading="lazy"
            referrerPolicy="no-referrer"
            onError={() => setBroken(true)}
            className={`size-full object-cover transition-transform duration-300 group-hover:scale-[1.03] ${card.available ? "" : "grayscale"}`}
          />
        ) : (
          <div className="flex size-full items-center justify-center text-[17px] font-semibold text-fg-subtle">{card.title.slice(0, 1)}</div>
        )}
        {card.badge && (
          <span className="absolute top-1.5 left-1.5 rounded-md bg-black/65 px-1.5 py-0.5 text-[11.5px] font-medium text-white">{card.badge}</span>
        )}
        {onPick && (
          <span
            className={`absolute right-1.5 bottom-1.5 flex size-7 items-center justify-center rounded-full shadow transition-colors ${
              picked ? "bg-accent text-on-accent" : "bg-surface-1/95 text-fg group-hover:bg-accent group-hover:text-on-accent"
            }`}
          >
            {picked ? <Check size={13} /> : <Plus size={13} />}
          </span>
        )}
      </div>
      <div className="space-y-0.5 px-2.5 pt-2 pb-2.5">
        <div className="flex items-start gap-1.5">
          {card.veg !== null && (
            <span className="pt-[3px]">
              <VegMark veg={card.veg} />
            </span>
          )}
          <span className="line-clamp-2 text-[13px] leading-snug font-medium text-fg">{card.title}</span>
        </div>
        {card.subtitle && <p className="truncate text-[12.5px] text-fg-subtle">{card.subtitle}</p>}
        <div className="flex items-center gap-2 pt-0.5 text-[12.5px]">
          {card.price && <span className="font-semibold text-fg">{card.price}</span>}
          {card.rating && (
            <span className="flex items-center gap-0.5 text-fg-muted">
              <Star size={11} className="fill-current text-warn" /> {card.rating}
            </span>
          )}
        </div>
        {card.meta.length > 0 && <p className="truncate text-[12px] text-fg-subtle">{card.meta.join(" · ")}</p>}
      </div>
    </>
  );
  const cls = `group block overflow-hidden rounded-xl border bg-surface-1 text-left transition-[border-color,box-shadow] ${
    picked ? "border-accent/60 shadow-[0_0_0_3px_var(--c-accent-soft)]" : "border-border"
  }`;
  return onPick ? (
    <button type="button" onClick={onPick} className={`${cls} hover:border-border-strong`} title={card.pick} data-testid="result-card">
      {body}
    </button>
  ) : (
    <div className={cls} data-testid="result-card">
      {body}
    </div>
  );
}
