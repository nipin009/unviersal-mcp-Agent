import { Loader2 } from "lucide-react";
import type { CSSProperties, ReactNode } from "react";
import type { Risk } from "../../api/types";
import { serverIcon, serverName } from "../../lib/serverMeta";

export function Spinner({ className = "", size = 14 }: { className?: string; size?: number }) {
  return <Loader2 className={`animate-spin ${className}`} size={size} aria-hidden />;
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-md bg-surface-2 px-1 font-sans text-[12.5px] font-medium text-fg-muted">
      {children}
    </kbd>
  );
}

export function Skeleton({ className = "", style }: { className?: string; style?: CSSProperties }) {
  return <div className={`skeleton ${className}`} style={style} aria-hidden />;
}

export type Tone = "neutral" | "accent" | "ok" | "warn" | "danger" | "info" | "violet";

const TONES: Record<Tone, string> = {
  neutral: "bg-surface-2 text-fg-muted ring-border",
  accent: "bg-accent-soft text-accent-fg ring-accent/20",
  ok: "bg-ok-soft text-ok ring-ok/20",
  warn: "bg-warn-soft text-warn ring-warn/25",
  danger: "bg-danger-soft text-danger ring-danger/20",
  info: "bg-info-soft text-info ring-info/20",
  violet: "bg-violet-soft text-violet ring-violet/20",
};

export function Badge({ children, tone = "neutral", className = "" }: { children: ReactNode; tone?: Tone; className?: string }) {
  return (
    <span
      className={`inline-flex h-5 items-center gap-1 rounded-md px-1.5 text-[13px] font-medium whitespace-nowrap ring-1 ring-inset ${TONES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

export const RISK_TONE: Record<Risk, Tone> = { read: "ok", write: "warn", destructive: "danger", external_comm: "violet" };
const RISK_LABEL: Record<Risk, string> = { read: "read", write: "write", destructive: "destructive", external_comm: "sends externally" };

export function RiskBadge({ risk }: { risk: Risk | null | undefined }) {
  if (!risk) return null;
  return <Badge tone={RISK_TONE[risk]}>{RISK_LABEL[risk]}</Badge>;
}

const DOT: Record<Tone, string> = {
  neutral: "bg-fg-subtle",
  accent: "bg-accent",
  ok: "bg-ok",
  warn: "bg-warn",
  danger: "bg-danger",
  info: "bg-info",
  violet: "bg-violet",
};

export function StatusDot({ tone, pulse = false, className = "" }: { tone: Tone; pulse?: boolean; className?: string }) {
  return (
    <span className={`relative inline-flex size-2 shrink-0 ${className}`} aria-hidden>
      {pulse && <span className={`absolute inset-0 animate-ping rounded-full opacity-60 ${DOT[tone]}`} />}
      <span className={`relative inline-flex size-2 rounded-full ${DOT[tone]}`} />
    </span>
  );
}

/** A server's mark: its icon on a bead, as on the thread. */
export function ServerTile({ name, size = "md", className = "" }: { name: string; size?: "xs" | "sm" | "md" | "lg"; className?: string }) {
  const Icon = serverIcon(name);
  const [dim, icon] = { xs: ["size-5", 11], sm: ["size-6", 13], md: ["size-9", 17], lg: ["size-11", 20] }[size] as [string, number];
  return (
    <span className={`inline-flex shrink-0 items-center justify-center rounded-full bg-fg text-bg ${dim} ${className}`} title={serverName(name)} aria-hidden>
      <Icon size={icon} strokeWidth={1.8} />
    </span>
  );
}

export function Callout({ tone = "danger", children, action }: { tone?: Tone; children: ReactNode; action?: ReactNode }) {
  const ring = { danger: "border-danger/25 bg-danger-soft", warn: "border-warn/30 bg-warn-soft", info: "border-info/25 bg-info-soft" }[
    tone as "danger" | "warn" | "info"
  ] ?? "border-border bg-surface-2";
  return (
    <div className={`flex animate-fade-in items-start gap-3 rounded-xl border px-3.5 py-2.5 text-[15px] ${ring}`} role={tone === "danger" ? "alert" : undefined}>
      <div className="min-w-0 flex-1 break-words text-fg">{children}</div>
      {action}
    </div>
  );
}

export function EmptyState({ icon, title, children, action }: { icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex animate-fade-in flex-col items-center justify-center gap-2 px-6 py-12 text-center">
      {icon && <div className="mb-1 flex size-10 items-center justify-center rounded-xl border border-border bg-surface-2 text-fg-muted">{icon}</div>}
      <p className="text-sm font-medium text-fg">{title}</p>
      {children && <div className="max-w-sm text-[15px] text-fg-muted">{children}</div>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}
