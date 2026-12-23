import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Tooltip } from "./tooltip";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "subtle";
type Size = "sm" | "md" | "lg" | "icon";

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-on-accent hover:bg-accent-hover disabled:opacity-45",
  secondary:
    "bg-surface-2 text-fg hover:bg-surface-3 disabled:opacity-50",
  subtle: "bg-surface-2 text-fg hover:bg-surface-3 disabled:opacity-50",
  ghost: "text-fg-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40",
  danger: "bg-danger text-bg hover:brightness-110 disabled:opacity-45",
};

const SIZES: Record<Size, string> = {
  icon: "", // IconButton sets its own square
  sm: "h-8 gap-1.5 rounded-[10px] px-3 text-[14px]",
  md: "h-9 gap-1.5 rounded-[10px] px-3.5 text-[14.5px]",
  lg: "h-[46px] gap-2 rounded-xl px-5 text-[16px]",
};

export const Button = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: Size }
>(function Button({ variant = "secondary", size = "md", className = "", type = "button", ...props }, ref) {
  return (
    <button
      ref={ref}
      type={type}
      {...props}
      className={`inline-flex shrink-0 items-center justify-center font-semibold whitespace-nowrap transition-[background-color,color,box-shadow,opacity,transform] duration-150 select-none active:scale-[0.98] disabled:cursor-not-allowed disabled:active:scale-100 ${SIZES[size]} ${VARIANTS[variant]} ${className}`}
    />
  );
});

/** A square icon button with a tooltip; `label` is also its accessible name. */
export const IconButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & {
    label: string;
    shortcut?: string;
    variant?: ButtonVariant;
    size?: "sm" | "md" | "lg";
    tooltip?: boolean;
    side?: "top" | "bottom" | "left" | "right";
    children: ReactNode;
  }
>(function IconButton({ label, shortcut, variant = "ghost", size = "md", tooltip = true, side, className = "", ...props }, ref) {
  const dim = size === "sm" ? "size-8 rounded-[10px]" : size === "lg" ? "size-11 rounded-xl" : "size-9 rounded-[10px]";
  const button = (
    <Button ref={ref} variant={variant} size="icon" aria-label={label} className={`!px-0 ${dim} ${className}`} {...props} />
  );
  return tooltip ? (
    <Tooltip content={label} shortcut={shortcut} side={side}>
      {button}
    </Tooltip>
  ) : (
    button
  );
});
