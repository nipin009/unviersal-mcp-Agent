/** Small SVG charts for the Activity page. Each draws at its real width, so labels keep their
 * size on any screen, and shows the exact values on hover and keyboard focus. */
import { useEffect, useRef, useState, type ReactNode } from "react";

/** Validated two-series pair (blue, orange), light and dark steps. */
export const SERIES = [
  { light: "#257de0", dark: "#338ced" },
  { light: "#f47230", dark: "#e76624" },
] as const;

const seriesVars = (i: number) => ({ ["--s" as string]: SERIES[i]!.light, ["--sd" as string]: SERIES[i]!.dark });

export function useWidth(initial = 640) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    const watch = new ResizeObserver(([e]) => e && setWidth(Math.max(200, Math.round(e.contentRect.width))));
    if (box.current) watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  return [box, width] as const;
}

export interface LinePoint {
  label: string; // axis
  title: string; // tooltip heading
  values: (number | null)[]; // one per series
  note?: ReactNode;
}

/** One or two lines over time on one axis, with an optional required minimum. */
export function LineChart({
  points,
  names,
  format,
  max,
  min = 0,
  required,
  label,
  height = 170,
  onPick,
  connect = false,
}: {
  points: LinePoint[];
  names: string[];
  format: (v: number) => string;
  max?: number;
  min?: number;
  required?: number;
  label: string;
  height?: number;
  onPick?: (index: number) => void;
  /** Most points are empty (nothing ran then): join the known ones and hover only those. */
  connect?: boolean;
}) {
  const [box, W] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const top = 8;
  const left = 44;
  const right = 14;
  const all = points.flatMap((p) => p.values.filter((v): v is number => v !== null));
  const hi = max ?? niceMax(Math.max(0, ...all));
  const x = (i: number) => left + (points.length === 1 ? (W - left - right) / 2 : (i / (points.length - 1)) * (W - left - right));
  const y = (v: number) => top + (1 - (v - min) / (hi - min || 1)) * height;
  const ticks = [min, min + (hi - min) / 2, hi];
  const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor((W - left) / 92))));
  const h = hover !== null ? points[hover] : undefined;
  const nearest = (clientX: number, target: SVGSVGElement) => {
    const px = clientX - target.getBoundingClientRect().left;
    const i = points.length === 1 ? 0 : Math.round(((px - left) / (W - left - right)) * (points.length - 1));
    return snap(Math.max(0, Math.min(points.length - 1, i)));
  };
  const known = points.map((p, i) => (p.values.some((v) => v !== null) ? i : -1)).filter((i) => i >= 0);
  const snap = (i: number) => (connect && known.length ? known.reduce((a, b) => (Math.abs(b - i) < Math.abs(a - i) ? b : a)) : i);
  const step = (by: 1 | -1) =>
    setHover((i) => {
      const stops = connect ? known : points.map((_, n) => n);
      const next = by > 0 ? stops.find((n) => n > (i ?? -1)) : stops.findLast((n) => n < (i ?? points.length));
      return next ?? i;
    });
  return (
    <div ref={box} className="relative">
      {names.length > 1 && <Legend items={names.map((n, i) => ({ name: n, ...SERIES[i]! }))} />}
      <svg
        width={W}
        height={height + top + 22}
        role="img"
        aria-label={label}
        tabIndex={0}
        className={`block outline-none focus-visible:ring-2 focus-visible:ring-border-strong ${onPick ? "cursor-pointer" : ""}`}
        onPointerMove={(e) => setHover(nearest(e.clientX, e.currentTarget))}
        onPointerLeave={() => setHover(null)}
        onBlur={() => setHover(null)}
        onClick={(e) => onPick?.(nearest(e.clientX, e.currentTarget))}
        onKeyDown={(e) => {
          if (e.key === "ArrowRight") step(1);
          else if (e.key === "ArrowLeft") step(-1);
          else if (e.key === "Enter" && hover !== null) onPick?.(hover);
        }}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line x1={left} x2={W - right} y1={y(t)} y2={y(t)} className="stroke-[var(--c-border)]" />
            <text x={left - 8} y={y(t) + 4} textAnchor="end" className="fill-[var(--c-fg-subtle)] text-[11px] tabular-nums">
              {format(t)}
            </text>
          </g>
        ))}
        {required !== undefined && (
          <g>
            <line x1={left} x2={W - right} y1={y(required)} y2={y(required)} strokeWidth={1.5} strokeDasharray="6 4" className="stroke-[var(--c-fg-muted)]" />
            <text x={left + 4} y={y(required) + 14} className="fill-[var(--c-fg-muted)] text-[11px]">
              Required {format(required)}
            </text>
          </g>
        )}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={top} y2={top + height} className="stroke-[var(--c-border-strong)]" />}
        {names.map((n, s) => (
          <g key={n} style={seriesVars(s)}>
            <path d={linePath(points, s, x, y, connect)} fill="none" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" className="stroke-[var(--s)] dark:stroke-[var(--sd)]" />
            {points.map((p, i) => {
              const v = p.values[s];
              const alone = points[i - 1]?.values[s] == null && points[i + 1]?.values[s] == null;
              if (v == null || !(alone || connect || points.length <= 12 || hover === i)) return null;
              return <circle key={i} cx={x(i)} cy={y(v)} r={hover === i ? 5 : 4} strokeWidth={2} className="fill-[var(--s)] stroke-bg dark:fill-[var(--sd)]" />;
            })}
          </g>
        ))}
        {points.map(
          (p, i) =>
            i % every === 0 && (
              <text key={i} x={x(i)} y={height + top + 17} textAnchor={points.length === 1 ? "middle" : i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"} className="fill-[var(--c-fg-subtle)] text-[11px]">
                {p.label}
              </text>
            ),
        )}
      </svg>
      {h && hover !== null && (
        <Tip x={x(hover)} width={W}>
          <div className="text-fg-subtle">{h.title}</div>
          {names.map((n, s) => (
            <div key={n} className="flex items-center gap-1.5">
              <span className="h-0.5 w-3 rounded bg-[var(--s)] dark:bg-[var(--sd)]" style={seriesVars(s)} aria-hidden />
              <span className="font-medium text-fg tabular-nums">{h.values[s] == null ? "–" : format(h.values[s]!)}</span>
              <span className="text-fg-subtle">{n}</span>
            </div>
          ))}
          {h.note}
        </Tip>
      )}
    </div>
  );
}

function linePath(points: LinePoint[], s: number, x: (i: number) => number, y: (v: number) => number, connect = false) {
  let d = "";
  let pen = false;
  points.forEach((p, i) => {
    const v = p.values[s];
    if (v == null) pen = pen && connect; // a gap, not a zero
    else {
      d += `${pen ? "L" : "M"}${x(i)},${y(v)}`;
      pen = true;
    }
  });
  return d;
}

function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return ([1, 2, 4, 5, 10].find((m) => m * p >= v) ?? 10) * p;
}

export interface Segment {
  key: string;
  label: string;
  light: string;
  dark: string;
}

/** Horizontal bars split into parts, one row each, on one scale. */
export function StackedRows({
  rows,
  segments,
  format,
  label,
}: {
  rows: { name: string; parts: Record<string, number>; total: number; note?: string }[];
  segments: readonly Segment[];
  format: (v: number) => string;
  label: string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.total));
  const [hover, setHover] = useState<string | null>(null);
  return (
    <div role="group" aria-label={label}>
      <Legend items={segments.map((s) => ({ name: s.label, light: s.light, dark: s.dark }))} />
      <ul onMouseLeave={() => setHover(null)}>
        {rows.map((r, i) => (
          <li
            key={r.name}
            tabIndex={0}
            onMouseEnter={() => setHover(r.name)}
            onFocus={() => setHover(r.name)}
            onBlur={() => setHover(null)}
            className="relative grid grid-cols-[8.5rem_1fr_3.5rem] items-center gap-3 rounded py-1 text-[12.5px] outline-none hover:bg-surface-2 focus-visible:bg-surface-2"
          >
            <span className="truncate pl-1 font-mono text-[12px] text-fg-muted">{r.name}</span>
            <span className="flex h-3 gap-[2px]">
              {segments
                .filter((s) => (r.parts[s.key] ?? 0) > 0)
                .map((s) => (
                  <span
                    key={s.key}
                    className="h-full bg-[var(--s)] last:rounded-r dark:bg-[var(--sd)]"
                    style={{ width: `${((r.parts[s.key] ?? 0) / max) * 100}%`, ["--s" as string]: s.light, ["--sd" as string]: s.dark }}
                  />
                ))}
            </span>
            <span className="pr-1 text-right text-fg tabular-nums">{format(r.total)}</span>
            {hover === r.name && (
              <div className={`pointer-events-none absolute left-[9.5rem] z-10 rounded-lg border border-border-strong bg-surface-1 px-2.5 py-1.5 shadow-[var(--shadow-pop)] ${i > rows.length / 2 ? "bottom-full" : "top-full"}`}>
                {segments.map((s) => (
                  <div key={s.key} className="flex items-center gap-1.5">
                    <span className="h-0.5 w-3 rounded bg-[var(--s)] dark:bg-[var(--sd)]" style={{ ["--s" as string]: s.light, ["--sd" as string]: s.dark }} aria-hidden />
                    <span className="font-medium text-fg tabular-nums">{format(r.parts[s.key] ?? 0)}</span>
                    <span className="text-fg-subtle">{s.label}</span>
                  </div>
                ))}
                {r.note && <div className="mt-0.5 text-fg-subtle">{r.note}</div>}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Legend({ items }: { items: { name: string; light: string; dark: string }[] }) {
  return (
    <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-[12.5px] text-fg-muted">
      {items.map((s) => (
        <li key={s.name} className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm bg-[var(--s)] dark:bg-[var(--sd)]" style={{ ["--s" as string]: s.light, ["--sd" as string]: s.dark }} aria-hidden />
          {s.name}
        </li>
      ))}
    </ul>
  );
}

function Tip({ x, width, children }: { x: number; width: number; children: ReactNode }) {
  const flip = x > width / 2;
  return (
    <div
      className="pointer-events-none absolute top-0 z-10 rounded-lg border border-border-strong bg-surface-1 px-2.5 py-1.5 text-[12.5px] whitespace-nowrap shadow-[var(--shadow-pop)]"
      style={flip ? { right: width - x + 10 } : { left: x + 10 }}
    >
      {children}
    </div>
  );
}
