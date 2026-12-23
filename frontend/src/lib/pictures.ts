import type { ToolMessage } from "../api/types";

/** A picture an image search found, or the preview picture of a web page. */
export interface Picture {
  title: string;
  image: string; // address of the picture itself
  page: string; // the page it is on
}

/** The entries of a web search result ("Title: ...", "URL: ...", "Image Source: ..." lines).
 * The chat gets a shortened copy of long results, so a last line cut off mid-address is dropped. */
function entries(result: ToolMessage): Record<string, string>[] {
  const text = result.truncated ? result.content.slice(0, result.content.lastIndexOf("\n") + 1) : result.content;
  return text.split(/\n+(?=Title: )/).map((block) => {
    const fields: Record<string, string> = {};
    for (const line of block.split("\n")) {
      const m = /^(Title|URL|Category|Image Source|Thumbnail): (.+)$/.exec(line.trim());
      if (m) fields[m[1]!] ??= m[2]!.trim();
    }
    return fields;
  });
}

const https = (url: string | undefined): url is string => !!url && url.startsWith("https://");
const bare = (url: string) => url.split(/[?#]/)[0]!;

const isSearch = (r: ToolMessage) => r.status === "success" && r.name === "web-search__searxng_web_search";

/** Pictures to show for a turn: those its image searches found, the ones the answer names first. */
export function picturesOf(results: ToolMessage[], answer: string, max = 8): Picture[] {
  const found = new Map<string, Picture>();
  for (const e of results.filter(isSearch).flatMap(entries)) {
    const image = e["Image Source"];
    if (e.Category !== "images" || !https(image) || found.has(bare(image))) continue;
    found.set(bare(image), { title: e.Title ?? "Picture", image, page: https(e.URL) ? e.URL : image });
  }
  const named = (p: Picture) => answer.includes(bare(p.image)) || answer.includes(p.page);
  const all = [...found.values()];
  return [...all.filter(named), ...all.filter((p) => !named(p))].slice(0, max);
}

/** Web pages the answer cites that came with a preview picture. */
export function citedPages(results: ToolMessage[], answer: string, max = 6): Picture[] {
  const found = new Map<string, Picture>();
  for (const e of results.filter(isSearch).flatMap(entries)) {
    if (e.Category === "images" || !https(e.URL) || !https(e.Thumbnail) || !answer.includes(e.URL.replace(/\/$/, ""))) continue;
    if (!found.has(e.URL)) found.set(e.URL, { title: e.Title ?? e.URL, image: e.Thumbnail, page: e.URL });
  }
  return [...found.values()].slice(0, max);
}

/** Addresses to try for a tile: Wikimedia originals are often several MB, so its 500 px copy first. */
export function tileSources(image: string): string[] {
  const m = /^(https:\/\/upload\.wikimedia\.org\/wikipedia\/[^/]+)\/(\w\/\w\w)\/([^/?]+\.(?:jpe?g|png))(?:\?|$)/i.exec(image);
  return m ? [`${m[1]}/thumb/${m[2]}/${m[3]}/500px-${m[3]}`, image] : [image];
}

export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}
