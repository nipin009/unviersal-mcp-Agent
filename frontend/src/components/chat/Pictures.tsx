import { ExternalLink } from "lucide-react";
import { useState } from "react";
import { hostOf, tileSources, type Picture } from "../../lib/pictures";
import { Dialog } from "../ui";

/** Pictures an image search found, in the answer. Ones that can't be loaded are left out. */
export function PictureGrid({ pictures }: { pictures: Picture[] }) {
  const [broken, setBroken] = useState<ReadonlySet<string>>(new Set());
  const [open, setOpen] = useState<Picture | null>(null);
  const shown = pictures.filter((p) => !broken.has(p.image));
  if (!shown.length) return <p className="text-[12.5px] text-fg-subtle">The pictures found could not be loaded.</p>;
  return (
    <>
      <ul className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 md:grid-cols-4" data-testid="picture-grid">
        {shown.map((p) => (
          <li key={p.image} className="min-w-0">
            <button type="button" onClick={() => setOpen(p)} aria-label={`Open picture: ${p.title}`} className="group block w-full text-left">
              <span className="block aspect-square overflow-hidden rounded-xl bg-surface-2">
                <Tile image={p.image} title={p.title} onBroken={() => setBroken((s) => new Set(s).add(p.image))} />
              </span>
            </button>
            <a
              href={p.page}
              target="_blank"
              rel="noopener noreferrer"
              title={p.title}
              className="mt-1 block truncate text-[12px] text-fg-subtle hover:text-fg hover:underline"
            >
              {hostOf(p.page)}
            </a>
          </li>
        ))}
      </ul>
      <Dialog
        open={open !== null}
        onOpenChange={(o) => !o && setOpen(null)}
        title={open?.title ?? "Picture"}
        width="max-w-4xl"
        testId="picture-dialog"
        footer={
          open && (
            <a href={open.page} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1.5 text-[13px] font-medium text-accent-fg hover:underline">
              <ExternalLink size={13} /> Open on {hostOf(open.page)}
            </a>
          )
        }
      >
        {open && <img src={open.image} alt={open.title} referrerPolicy="no-referrer" className="mx-auto max-h-[70vh] max-w-full rounded-xl object-contain" />}
      </Dialog>
    </>
  );
}

function Tile({ image, title, onBroken }: { image: string; title: string; onBroken: () => void }) {
  const [attempt, setAttempt] = useState(0);
  const sources = tileSources(image);
  return (
    <img
      src={sources[attempt]}
      alt={title}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => (attempt + 1 < sources.length ? setAttempt(attempt + 1) : onBroken())}
      className="size-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
    />
  );
}

/** Web pages the answer cites, with their preview pictures. */
export function CitedPages({ pages }: { pages: Picture[] }) {
  return (
    <ul className="grid gap-2 sm:grid-cols-2" aria-label="Sources" data-testid="cited-pages">
      {pages.map((p) => (
        <li key={p.page} className="min-w-0">
          <a href={p.page} target="_blank" rel="noopener noreferrer" className="flex items-center gap-3 rounded-xl bg-surface-1 p-2 pr-3 transition-colors hover:bg-surface-2">
            <PagePreview image={p.image} />
            <span className="min-w-0">
              <span className="line-clamp-2 text-[12.5px] leading-snug font-medium text-fg">{p.title}</span>
              <span className="block truncate text-[12px] text-fg-subtle">{hostOf(p.page)}</span>
            </span>
          </a>
        </li>
      ))}
    </ul>
  );
}

function PagePreview({ image }: { image: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) return null;
  return <img src={image} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setBroken(true)} className="h-11 w-20 shrink-0 rounded-lg bg-surface-2 object-cover" />;
}
