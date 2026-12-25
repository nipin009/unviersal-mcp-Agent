import { useEffect, useImperativeHandle, useRef, type ReactNode, type Ref } from "react";

const HEIGHT = 166;
/** Where the thread turns: x as a part of the width, y in px. The beads hang at the inner turns. */
const TURNS = [
  { x: 0, y: 50 },
  { x: 0.14, y: 94 },
  { x: 0.32, y: 38 },
  { x: 0.5, y: 101 },
  { x: 0.68, y: 43 },
  { x: 0.86, y: 91 },
  { x: 1, y: 57 },
];
export const BEAD_SPOTS = TURNS.slice(1, -1).map((t) => t.x);
const N = 96; // points along the string
const TENSION = 0.22;
const RETURN = 0.004;
const DAMPING = 0.045;

function restingY(x: number): number {
  const i = Math.max(1, TURNS.findIndex((t) => t.x >= x));
  const a = TURNS[i - 1]!;
  const b = TURNS[i]!;
  const t = (x - a.x) / (b.x - a.x);
  return a.y + ((b.y - a.y) * (1 - Math.cos(Math.PI * t))) / 2;
}
const REST = Array.from({ length: N }, (_, i) => restingY(i / (N - 1)));

export interface ThreadHandle {
  /** Set the string swinging at a point (0 to 1 across), as if plucked. */
  pluck: (x: number, force: number) => void;
}

/** The thread as a string: brushing it with the pointer sets it swinging, and the beads on it
 * ride along. Still at rest: nothing runs until it is touched. */
export function LivingThread({ ref, label, beads }: { ref?: Ref<ThreadHandle>; label?: string; beads: { key: string; node: ReactNode }[] }) {
  const box = useRef<HTMLDivElement>(null);
  const path = useRef<SVGPathElement>(null);
  const items = useRef<(HTMLDivElement | null)[]>([]);
  const pluck = useRef<ThreadHandle["pluck"]>(() => undefined);
  useImperativeHandle(ref, () => ({ pluck: (x, f) => pluck.current(x, f) }), []);

  useEffect(() => {
    const el = box.current!;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    const off = new Float64Array(N); // how far each point is from rest
    const vel = new Float64Array(N);
    let width = el.clientWidth;
    let frame = 0;
    let last: { x: number; y: number } | null = null;

    function draw() {
      const step = width / (N - 1);
      let d = `M0 ${(REST[0]! + off[0]!).toFixed(1)}`;
      for (let i = 1; i < N; i++) d += `L${(i * step).toFixed(1)} ${(REST[i]! + off[i]!).toFixed(1)}`;
      path.current?.setAttribute("d", d);
      BEAD_SPOTS.forEach((x, i) => {
        const bead = items.current[i];
        if (bead) bead.style.transform = `translate(${(x * width).toFixed(1)}px, ${(restingY(x) + off[Math.round(x * (N - 1))]!).toFixed(1)}px)`;
      });
    }
    function tick() {
      for (let s = 0; s < 3; s++) {
        for (let i = 1; i < N - 1; i++) vel[i] = (vel[i]! + TENSION * (off[i - 1]! - 2 * off[i]! + off[i + 1]!) - RETURN * off[i]!) * (1 - DAMPING / 3);
        for (let i = 1; i < N - 1; i++) off[i] = Math.max(-34, Math.min(34, off[i]! + vel[i]!));
      }
      let moving = 0;
      for (let i = 0; i < N; i++) moving = Math.max(moving, Math.abs(off[i]!), Math.abs(vel[i]!) * 8);
      if (moving < 0.15) {
        off.fill(0);
        vel.fill(0);
        frame = 0;
      } else frame = requestAnimationFrame(tick);
      draw();
    }
    pluck.current = (x, force) => {
      if (still.matches) return;
      const at = x * (N - 1);
      for (let i = 1; i < N - 1; i++) vel[i] = vel[i]! + force * Math.exp(-(((i - at) / 4) ** 2));
      frame ||= requestAnimationFrame(tick);
    };
    function onMove(e: PointerEvent) {
      const r = el.getBoundingClientRect();
      const p = { x: e.clientX - r.left, y: e.clientY - r.top };
      if (last && p.x > 0 && p.x < width) {
        const x = p.x / width;
        const line = restingY(x);
        const crossed = (last.y - line) * (p.y - line) <= 0 && last.y !== p.y;
        if (crossed) pluck.current(x, Math.max(-5, Math.min(5, (p.y - last.y) * 0.35)));
      }
      last = p;
    }
    const onLeave = () => (last = null);
    const size = new ResizeObserver(() => {
      width = el.clientWidth;
      draw();
    });
    size.observe(el);
    draw();
    const hello = setTimeout(() => pluck.current(0.5, 2.6), 520); // once it is drawn
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerleave", onLeave);
    return () => {
      clearTimeout(hello);
      cancelAnimationFrame(frame);
      size.disconnect();
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerleave", onLeave);
    };
  }, []);

  return (
    <div ref={box} role={label ? "group" : undefined} aria-label={label} className="relative shrink-0" style={{ height: HEIGHT }}>
      <svg className="absolute inset-0 size-full overflow-visible" aria-hidden>
        <path ref={path} pathLength={1} className="thread-draw" fill="none" stroke="var(--c-accent)" strokeWidth="1.75" strokeLinejoin="round" />
      </svg>
      {beads.slice(0, BEAD_SPOTS.length).map((b, i) => (
        <div
          key={i}
          ref={(node) => {
            items.current[i] = node;
          }}
          className="absolute top-0 left-0"
        >
          <div key={b.key} className="bead-in absolute -top-[21px] -left-[38px] w-[76px]" style={{ animationDelay: `${120 + i * 70}ms` }}>
            {b.node}
          </div>
        </div>
      ))}
    </div>
  );
}
