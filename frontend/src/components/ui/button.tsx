import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Tooltip } from "./tooltip";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "subtle";
type Size = "sm" | "md" | "lg";

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-on-accent shadow-[inset_0_1px_0_rgb(255_255_255/0.12),0_1px_2px_rgb(0_0_0/0.2)] hover:bg-accent-hover disabled:opacity-45",
  secondary:
    "border border-border-strong bg-surface-1 text-fg shadow-[0_1px_2px_rgb(0_0_0/0.04)] hover:bg-surface-2 disabled:opacity-50",
  subtle: "bg-surface-2 text-fg hover:bg-surface-3 disabled:opacity-50",
  ghost: "text-fg-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40",
  danger: "bg-danger text-white hover:brightness-110 disabled:opacity-45",
};

const SIZES: Record<Size, string> = {
  sm: "h-7 gap-1.5 rounded-md px-2.5 text-[12.5px]",
  md: "h-8 gap-1.5 rounded-lg px-3 text-[13px]",
  lg: "h-10 gap-2 rounded-lg px-4 text-sm",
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
      className={`inline-flex shrink-0 items-center justify-center font-medium whitespace-nowrap transition-[background-color,color,box-shadow,opacity,transform] duration-150 select-none active:scale-[0.98] disabled:cursor-not-allowed disabled:active:scale-100 ${SIZES[size]} ${VARIANTS[variant]} ${className}`}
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
  const dim = size === "sm" ? "size-7 rounded-md" : size === "lg" ? "size-10 rounded-xl" : "size-8 rounded-lg";
  const button = (
    <Button ref={ref} variant={variant} aria-label={label} className={`!px-0 ${dim} ${className}`} {...props} />
  );
  return tooltip ? (
    <Tooltip content={label} shortcut={shortcut} side={side}>
      {button}
    </Tooltip>
  ) : (
    button
  );
});
