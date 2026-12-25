import {
  AppWindow, BookMarked, BookOpen, Calculator, CalendarClock, CalendarDays, ChartColumn, Clock, ConciergeBell, Database, FilePen, FileText, Folder, FolderGit2,
  GitBranch, Globe, HardDrive, Laptop, Library, ListTodo, Mail, MapPin, NotebookText, Plane, Plug, Sheet, ShoppingBasket, Ticket, UtensilsCrossed, type LucideIcon,
} from "lucide-react";

/** Presentation details for MCP servers: display names, icons and starter prompts. */

const NAMES: Record<string, string> = {
  "nexus-core": "Hugo Core",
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
  "google-tasks": "Google Tasks",
  "google-docs": "Google Docs",
  "google-sheets": "Google Sheets",
  flights: "Flights",
  deepwiki: "DeepWiki",
  documents: "Documents",
  schedules: "Schedules",
  // Swiggy is no longer connected; its names and icons are for conversations that used it.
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
  "google-tasks": ListTodo,
  "google-docs": FilePen,
  "google-sheets": Sheet,
  flights: Plane,
  deepwiki: BookMarked,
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

/** Ideas for the start page, for connected apps only, in the order the apps are offered. */
const IDEAS: Record<string, string[]> = {
  gmail: ["Summarize my unread emails from today", "Which emails are still waiting for my reply?", "Find the latest invoice in my inbox"],
  calendar: ["What's on my calendar tomorrow?", "When am I free for an hour this week?", "What do I have planned next Friday?"],
  "web-search": ["What are the top tech news stories today?", "Compare the two newest iPhones", "Show me pictures of the northern lights"],
  maps: ["Find coffee shops near Connaught Place, New Delhi", "How long is the drive from Delhi to Agra?", "Find a pharmacy near India Gate"],
  flights: ["Find the cheapest flight from Delhi to Mumbai next Friday", "Find flights from Bangalore to Goa this Saturday", "Find a return flight from Delhi to Dubai, 10 to 17 March"],
  "google-tasks": ["What's on my Google Tasks list?", "Add “pay rent” to my Google Tasks for Friday", "Which of my Google tasks are overdue?"],
  "nexus-core": ["What's the weather in Pune this week?", "What time is it in Tokyo and New York right now?", "Convert 250 US dollars to rupees"],
  schedules: ["Remind me tomorrow at 9 am to call the bank", "Every weekday at 8 am, give me the top tech news", "What do you have scheduled for me?"],
  laptop: ["Find my resume on my laptop", "What's in my Downloads folder?", "Find the PDFs I saved this week"],
  drive: ["Find my most recent files in Google Drive", "Find the spreadsheet I edited last in Drive", "Summarize my newest Google Drive document"],
  notion: ["Find my most recent Notion pages", "Search my Notion for meeting notes", "Summarize my latest Notion page"],
  github: ["List my GitHub repositories with open pull requests", "What changed in my most recent repository?", "Show the open issues assigned to me"],
  research: ["Find recent research papers on small language models", "What does Wikipedia say about the Chola dynasty?", "Summarize a YouTube video from its link"],
  reports: ["Make a bar chart of monthly revenue from the demo store", "Turn my notes into a Word document", "Make a spreadsheet to track my monthly budget"],
  "google-sheets": ["Read my budget spreadsheet and total each category", "Add a row to my expenses sheet"],
  "google-docs": ["Summarize a Google Doc for me", "Add today's notes to the end of my Google Doc"],
  analysis: ["Compound 2,500 at 6.5% for 7 years, monthly", "Which region sold the most in my CSV file?", "Use Python to find the primes below 200"],
  postgres: ["Which product category had the most revenue?", "How many customers does the demo store have?"],
  filesystem: ["List the files in my workspace and summarize them", "Write a packing list to a file in my workspace"],
  deepwiki: ["Explain how the GitHub project langchain-ai/langgraph works"],
};

/** The connected apps that have ideas to offer. */
export function startersFor(connected: string[]): string[] {
  return Object.keys(IDEAS).filter((s) => connected.includes(s));
}

export function ideasFor(server: string): string[] {
  return IDEAS[server] ?? [];
}
