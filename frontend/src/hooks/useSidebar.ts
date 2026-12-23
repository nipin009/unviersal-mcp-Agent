import { useCallback, useEffect, useRef, useState } from "react";

const MIN = 220;
const MAX = 400;
const clamp = (w: number) => Math.min(MAX, Math.max(MIN, Math.round(w)));

/** The sidebar's width and whether it is collapsed to icons; both are remembered. */
export function useSidebar() {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("nexus.sidebar") === "collapsed");
  const [width, setWidth] = useState(() => clamp(Number(localStorage.getItem("nexus.sidebar.width")) || 264));
  useEffect(() => localStorage.setItem("nexus.sidebar", collapsed ? "collapsed" : "open"), [collapsed]);
  useEffect(() => localStorage.setItem("nexus.sidebar.width", String(width)), [width]);
  /** Dragged well below the smallest width, it folds to icons; dragged out again, it opens. */
  const resize = useCallback((w: number) => {
    setCollapsed(w < MIN - 50);
    if (w >= MIN - 50) setWidth(clamp(w));
  }, []);
  const toggle = useCallback(() => setCollapsed((c) => !c), []);
  return { collapsed, width, resize, toggle, min: MIN, max: MAX };
}
export type SidebarPanel = ReturnType<typeof useSidebar>;

/** Drag handling for the panel's edge. */
export function useSidebarDrag(panel: SidebarPanel) {
  const stop = useRef<(() => void) | null>(null);
  useEffect(() => () => stop.current?.(), []);
  return (e: React.PointerEvent<HTMLElement>) => {
    e.preventDefault();
    const left = e.currentTarget.parentElement!.getBoundingClientRect().left;
    const move = (m: PointerEvent) => panel.resize(m.clientX - left);
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      document.body.style.cursor = "";
      stop.current = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    document.body.style.cursor = "col-resize";
    stop.current = end;
  };
}
