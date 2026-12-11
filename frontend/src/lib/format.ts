/** Durations: 850 ms, 4.2 s, 1.5 min. */
export const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60_000).toFixed(1)} min`;

export const fmtNum = (n: number | null | undefined) => (n == null ? "–" : n.toLocaleString());

/** A message time: "2:14 PM" today, "Dec 9, 2:14 PM" this year, else with the year. */
export function fmtMessageTime(iso: string, now = new Date()): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return time;
  const date = d.toLocaleDateString([], d.getFullYear() === now.getFullYear() ? { month: "short", day: "numeric" } : { dateStyle: "medium" });
  return `${date}, ${time}`;
}

export const fmtDateTime = (iso: string) => new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" });

/** "github__create_issue" -> { server: "github", tool: "create issue" } */
export function splitToolName(name: string): { server: string; tool: string } {
  const i = name.indexOf("__");
  if (i < 0) return { server: "", tool: name.replaceAll("_", " ") };
  return { server: name.slice(0, i), tool: name.slice(i + 2).replaceAll("_", " ") };
}

export type DateGroup = "Today" | "Yesterday" | "Previous 7 days" | "Previous 30 days" | "Older";

/** Sidebar groups by last activity, in the user's local time. */
export function dateGroup(iso: string, now = new Date()): DateGroup {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diff = Math.round((day(now) - day(new Date(iso))) / 86_400_000);
  if (diff <= 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff < 7) return "Previous 7 days";
  if (diff < 30) return "Previous 30 days";
  return "Older";
}

export function groupByDate<T extends { updated_at: string }>(items: T[]): [DateGroup, T[]][] {
  const groups = new Map<DateGroup, T[]>();
  const now = new Date();
  for (const it of items) {
    const g = dateGroup(it.updated_at, now);
    groups.set(g, [...(groups.get(g) ?? []), it]);
  }
  return [...groups.entries()];
}

export function greeting(now = new Date()): string {
  const h = now.getHours();
  return h < 5 ? "Good evening" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}
