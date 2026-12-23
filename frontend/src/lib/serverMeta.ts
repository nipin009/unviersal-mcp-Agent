import {
  AppWindow, BookOpen, Calculator, CalendarClock, CalendarDays, ChartColumn, Clock, ConciergeBell, Database, FileText, Folder, FolderGit2,
  GitBranch, Globe, HardDrive, Laptop, Library, Mail, MapPin, NotebookText, Plug, ShoppingBasket, Ticket, UtensilsCrossed, type LucideIcon,
} from "lucide-react";

/** Presentation details for MCP servers: display names, icons and starter prompts. */

const NAMES: Record<string, string> = {
  "nexus-core": "Nexus Core",
  filesystem: "Files",
  research: "Research",
  analysis: "Analysis",
  maps: "Maps",
  reports: "Reports",
  git: "Git",
  "web-search": "Web Search",
  playwright: "Browser",
  postgres: "Postgres",
  context7: "Context7",
  github: "GitHub",
  notion: "Notion",
  gmail: "Gmail",
  calendar: "Calendar",
  drive: "Drive",
  documents: "Documents",
  schedules: "Schedules",
  "swiggy-food": "Swiggy Food",
  "swiggy-instamart": "Instamart",
  "swiggy-dineout": "Dineout",
  "swiggy-scenes": "Swiggy Scenes",
};

export function serverName(name: string): string {
  return NAMES[name] ?? name.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

const ICONS: Record<string, LucideIcon> = {
  documents: FileText,
  "nexus-core": Clock,
  gmail: Mail,
  postgres: Database,
  reports: ChartColumn,
  maps: MapPin,
  research: BookOpen,
  "web-search": Globe,
  calendar: CalendarDays,
  drive: HardDrive,
  github: FolderGit2,
  git: GitBranch,
  notion: NotebookText,
  filesystem: Folder,
  laptop: Laptop,
  analysis: Calculator,
  playwright: AppWindow,
  context7: Library,
  schedules: CalendarClock,
  "swiggy-food": UtensilsCrossed,
  "swiggy-dineout": ConciergeBell,
  "swiggy-instamart": ShoppingBasket,
  "swiggy-scenes": Ticket,
};

/** An app's icon, the same everywhere. */
export function serverIcon(name: string): LucideIcon {
  return ICONS[name] ?? Plug;
}

/** Starter prompts, shown only for servers that are connected. */
export const SUGGESTIONS: Record<string, string[]> = {
  gmail: ["Summarize my unread emails from today"],
  calendar: ["What's on my calendar tomorrow?"],
  "web-search": ["What are the top tech news stories today?"],
  research: ["Find recent research papers on small language models"],
  maps: ["Find coffee shops near Connaught Place, New Delhi"],
  github: ["List my GitHub repositories with open pull requests"],
  notion: ["Find my most recent Notion pages"],
  drive: ["Find my most recent files in Google Drive"],
  reports: ["Make a bar chart of monthly revenue from the demo store"],
  postgres: ["Which product category had the most revenue?"],
  "nexus-core": ["What time is it in Tokyo and New York right now?", "What's the weather in Pune this week?"],
  filesystem: ["List the files in my workspace and summarize them"],
  analysis: ["Compound 2,500 at 6.5% for 7 years, monthly"],
  "swiggy-food": ["Show my recent Swiggy food orders"],
  "swiggy-instamart": ["What's in my Instamart cart?"],
  "swiggy-dineout": ["Find a place to book a table for 4 this Saturday evening"],
  "swiggy-scenes": ["Any comedy shows near me this weekend?"],
};

export function suggestionsFor(connected: string[], max = 4): { server: string; text: string }[] {
  const order = ["gmail", "calendar", "web-search", "nexus-core", "maps", "github", "research", "reports", "notion", "drive", "postgres", "filesystem", "analysis", "swiggy-food", "swiggy-dineout", "swiggy-scenes", "swiggy-instamart"];
  const out: { server: string; text: string }[] = [];
  for (const s of order) {
    if (!connected.includes(s)) continue;
    const text = SUGGESTIONS[s]?.[0];
    if (text) out.push({ server: s, text });
    if (out.length >= max) break;
  }
  return out;
}
