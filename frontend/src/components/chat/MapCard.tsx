import { ExternalLink, MapPin, Navigation } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { MapData } from "../../api/types";

// OpenStreetMap's standard tiles: free, no key; the attribution is required by their licence.
const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors';
const GOOGLE = /^https:\/\/www\.google\.com\/maps\//;

const escape = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function pin(text: string, color: string) {
  return `<div style="display:flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50% 50% 50% 0;transform:rotate(-45deg);background:${color};border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4)"><span style="transform:rotate(45deg);color:#fff;font:600 11px/1 system-ui,sans-serif">${escape(text)}</span></div>`;
}

/** Places (numbered as in the answer) or a route, on an OpenStreetMap map, with links that open
 * them in Google Maps. Leaflet is loaded only when a map is shown. */
export function MapCard({ map }: { map: MapData }) {
  const box = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const google = map.google_url && GOOGLE.test(map.google_url) ? map.google_url : null;

  useEffect(() => {
    let disposed = false;
    let instance: { remove: () => void } | undefined;
    void Promise.all([import("leaflet"), import("leaflet/dist/leaflet.css")])
      .then(([mod]) => {
        const L = mod.default;
        if (disposed || !box.current) return;
        const m = L.map(box.current, { scrollWheelZoom: false, attributionControl: true });
        instance = m;
        L.tileLayer(TILES, { maxZoom: 19, attribution: ATTRIBUTION }).addTo(m);
        const bounds = L.latLngBounds([]);
        if (map.kind === "route" && map.route?.length) {
          const line = L.polyline(map.route, { color: "#6366f1", weight: 5, opacity: 0.85 }).addTo(m);
          bounds.extend(line.getBounds());
        }
        map.points.forEach((p, i) => {
          const isRoute = map.kind === "route";
          const text = isRoute ? (i === 0 ? "A" : "B") : String(i + 1);
          const color = isRoute ? (i === 0 ? "#16a34a" : "#dc2626") : "#6366f1";
          const icon = L.divIcon({ html: pin(text, color), className: "", iconSize: [26, 26], iconAnchor: [13, 26], popupAnchor: [0, -24] });
          const link = p.google_url && GOOGLE.test(p.google_url)
            ? `<br><a href="${escape(p.google_url)}" target="_blank" rel="noopener noreferrer">Open in Google Maps</a>`
            : "";
          L.marker([p.lat, p.lon], { icon, title: p.label })
            .bindPopup(`<b>${escape(p.label)}</b>${p.detail ? `<br><span style="opacity:.75">${escape(p.detail)}</span>` : ""}${link}`)
            .addTo(m);
          bounds.extend([p.lat, p.lon]);
        });
        if (bounds.isValid()) m.fitBounds(bounds, { padding: [28, 28], maxZoom: 16 });
        else m.setView([20, 78], 4);
      })
      .catch(() => setFailed(true));
    return () => {
      disposed = true;
      instance?.remove();
    };
  }, [map]);

  return (
    <div className="animate-rise-in overflow-hidden rounded-xl border border-border bg-surface-1" data-testid="map-card">
      <div className="flex items-center gap-2 border-b border-border px-3.5 py-2.5">
        {map.kind === "route" ? <Navigation size={13} className="text-accent-fg" /> : <MapPin size={13} className="text-accent-fg" />}
        <span className="min-w-0 truncate text-[13px] font-medium text-fg">
          {map.kind === "route"
            ? `${map.points[0]?.label ?? "Start"} → ${map.points[1]?.label ?? "Destination"}`
            : `${map.points.length} place${map.points.length === 1 ? "" : "s"} on the map`}
        </span>
        {map.summary && <span className="shrink-0 text-[12.5px] text-fg-subtle">{map.summary}</span>}
        {google && (
          <a
            href={google}
            target="_blank"
            rel="noopener noreferrer"
            className="ml-auto flex shrink-0 items-center gap-1 rounded-md border border-border bg-surface-2 px-2 py-1 text-[12.5px] font-medium text-fg hover:border-border-strong"
          >
            <ExternalLink size={12} /> Open in Google Maps
          </a>
        )}
      </div>
      {failed ? (
        <p className="px-3.5 py-6 text-center text-[12.5px] text-fg-subtle">The map could not be loaded.</p>
      ) : (
        <div ref={box} className="h-72 w-full bg-surface-2 sm:h-80" data-testid="map" />
      )}
      {map.kind === "places" && (
        <ol className="flex flex-wrap gap-x-3 gap-y-1 border-t border-border px-3.5 py-2 text-[12.5px] text-fg-muted">
          {map.points.map((p, i) => (
            <li key={`${p.lat},${p.lon},${i}`}>
              {p.google_url && GOOGLE.test(p.google_url) ? (
                <a href={p.google_url} target="_blank" rel="noopener noreferrer" className="hover:text-fg hover:underline" title="Open in Google Maps">
                  <span className="font-semibold text-accent-fg">{i + 1}</span> {p.label}
                </a>
              ) : (
                <>
                  <span className="font-semibold text-accent-fg">{i + 1}</span> {p.label}
                </>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
