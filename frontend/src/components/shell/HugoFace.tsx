import { useEffect, useRef, useState } from "react";

const ROUND_MS = 21_000; // as in thread.css
/** An animation delay that puts a face drawn now in step with the ones already on the page. */
export const coloursInStep = () => `-${Math.round(performance.now() % ROUND_MS)}ms`;

/** Hugo: a round head whose two eyes and smile make the letter H.
 * `alive` lets him blink and watch the pointer (or the field being typed in); `busy` has him
 * glance from side to side while he works. His head keeps changing colour. */
export function HugoFace({ size = 24, alive = false, busy = false, className = "" }: { size?: number; alive?: boolean; busy?: boolean; className?: string }) {
  const svg = useRef<SVGSVGElement>(null);
  const look = useRef<SVGGElement>(null);
  const [inStep] = useState(coloursInStep);

  useEffect(() => {
    if (!alive || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0;
    const lookAt = (x: number, y: number) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const r = svg.current?.getBoundingClientRect();
        if (!r || !look.current) return;
        const dx = x - (r.left + r.width / 2);
        const dy = y - (r.top + r.height / 2);
        const far = Math.hypot(dx, dy) || 1;
        const reach = 3 * Math.min(1, far / 160); // in viewBox units
        look.current.style.transform = `translate(${((dx / far) * reach).toFixed(2)}px, ${((dy / far) * reach).toFixed(2)}px)`;
      });
    };
    const pointer = (e: PointerEvent) => lookAt(e.clientX, e.clientY);
    const typing = (e: Event) => {
      if (!(e.target instanceof HTMLElement)) return;
      const r = e.target.getBoundingClientRect();
      lookAt(r.left + Math.min(r.width, 240), r.top + r.height / 2);
    };
    window.addEventListener("pointermove", pointer, { passive: true });
    window.addEventListener("input", typing);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", pointer);
      window.removeEventListener("input", typing);
    };
  }, [alive]);

  return (
    <svg ref={svg} width={size} height={size} viewBox="0 0 32 32" className={`hugo shrink-0 ${alive ? "hugo-alive" : ""} ${busy ? "hugo-busy" : ""} ${className}`} aria-hidden>
      <circle cx="16" cy="16" r="16" className="hugo-colours" style={{ animationDelay: inStep }} />
      <g ref={look} className="hugo-look">
        <path d="M11 16.2Q16 20.6 21 16.2" fill="none" stroke="#17171b" strokeWidth="2.7" />
        <rect className="hugo-eye" x="8.9" y="9" width="4.2" height="13.4" rx="2.1" fill="#17171b" />
        <rect className="hugo-eye" x="18.9" y="9" width="4.2" height="13.4" rx="2.1" fill="#17171b" />
      </g>
    </svg>
  );
}
