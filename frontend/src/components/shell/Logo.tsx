/** The Nexus mark: an N drawn as one thread through two beads. */
export function Logo({ size = 24, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" className={`shrink-0 ${className}`} aria-hidden>
      <path d="M3 25C8 25 8 9 12 9S18 23 22 23 24 7 29 7" stroke="var(--c-accent)" strokeWidth="3.2" strokeLinecap="round" />
      <circle cx="12" cy="9" r="4.2" fill="var(--c-fg)" />
      <circle cx="22" cy="23" r="4.2" fill="var(--c-fg)" />
    </svg>
  );
}
