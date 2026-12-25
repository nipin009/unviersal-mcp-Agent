import type { User } from "../api/types";

/** The user's photo, or the first letter of their name. */
export function Avatar({ user, size, className = "" }: { user: User; size: number; className?: string }) {
  if (user.avatar) return <img src={user.avatar} alt="" width={size} height={size} className={`shrink-0 rounded-full object-cover ${className}`} style={{ width: size, height: size }} />;
  return (
    <span className={`flex shrink-0 items-center justify-center rounded-full bg-surface-3 font-semibold text-fg ${className}`} style={{ width: size, height: size, fontSize: Math.round(size * 0.5) }} aria-hidden>
      {[...(user.display_name.trim() || user.email)][0]?.toUpperCase()}
    </span>
  );
}
