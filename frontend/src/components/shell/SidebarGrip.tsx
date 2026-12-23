import { useSidebarDrag, type SidebarPanel } from "../../hooks/useSidebar";

/** The edge of the sidebar: drag it, or focus it and use the arrow keys. */
export function SidebarGrip({ panel }: { panel: SidebarPanel }) {
  const onPointerDown = useSidebarDrag(panel);
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
      aria-valuenow={panel.collapsed ? 0 : panel.width}
      aria-valuemin={0}
      aria-valuemax={panel.max}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onDoubleClick={panel.toggle}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft" && !panel.collapsed) panel.resize(panel.width === panel.min ? 0 : panel.width - 24);
        if (e.key === "ArrowRight") panel.resize(panel.collapsed ? panel.min : panel.width + 24);
      }}
      className="group absolute inset-y-0 -right-2 z-20 hidden w-4 cursor-col-resize touch-none items-center justify-center md:flex"
    >
      <span className="h-11 w-1 rounded-full bg-border-strong transition-colors group-hover:bg-accent" />
    </div>
  );
}
