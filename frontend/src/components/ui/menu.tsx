import * as M from "@radix-ui/react-dropdown-menu";
import { Check } from "lucide-react";
import type { ReactNode } from "react";

export const Menu = M.Root;
export const MenuTrigger = M.Trigger;

export function MenuContent({ children, align = "end", side = "bottom", className = "" }: { children: ReactNode; align?: "start" | "end" | "center"; side?: "top" | "bottom" | "left" | "right"; className?: string }) {
  return (
    <M.Portal>
      <M.Content
        align={align}
        side={side}
        sideOffset={6}
        className={`z-50 min-w-48 animate-scale-in rounded-xl border border-border-strong bg-surface-1 p-1 shadow-[var(--shadow-pop)] ${className}`}
      >
        {children}
      </M.Content>
    </M.Portal>
  );
}

const ITEM =
  "flex h-8 cursor-default items-center gap-2 rounded-lg px-2 text-[13px] text-fg outline-none select-none data-[disabled]:opacity-45 data-[highlighted]:bg-surface-2";

export function MenuItem({ children, onSelect, danger, icon, disabled }: { children: ReactNode; onSelect?: () => void; danger?: boolean; icon?: ReactNode; disabled?: boolean }) {
  return (
    <M.Item className={`${ITEM} ${danger ? "text-danger data-[highlighted]:bg-danger-soft" : ""}`} onSelect={onSelect} disabled={disabled}>
      {icon && <span className="flex w-4 justify-center text-fg-muted">{icon}</span>}
      {children}
    </M.Item>
  );
}

export function MenuRadio<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; icon?: ReactNode }[] }) {
  return (
    <M.RadioGroup value={value} onValueChange={(v) => onChange(v as T)}>
      {options.map((o) => (
        <M.RadioItem key={o.value} value={o.value} className={ITEM}>
          {o.icon && <span className="flex w-4 justify-center text-fg-muted">{o.icon}</span>}
          <span className="flex-1">{o.label}</span>
          <M.ItemIndicator>
            <Check size={14} className="text-accent-fg" />
          </M.ItemIndicator>
        </M.RadioItem>
      ))}
    </M.RadioGroup>
  );
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <M.Label className="px-2 pt-1.5 pb-1 text-[11px] font-medium text-fg-subtle">{children}</M.Label>;
}

export function MenuSeparator() {
  return <M.Separator className="my-1 h-px bg-border" />;
}
