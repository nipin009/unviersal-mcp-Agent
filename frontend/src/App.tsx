import { flushSync } from "react-dom";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api/client";
import type { ModelOption, ServerStatus, Thread, ToolInfo } from "./api/types";
import { ChatView } from "./components/chat/ChatView";
import { preferredModel } from "./components/ModelPicker";
import { ShellContext } from "./components/shell/ShellContext";
import { SidebarGrip } from "./components/shell/SidebarGrip";
import { Sidebar, type NavKey } from "./components/Sidebar";
import { Spinner, useToast, type Tone } from "./components/ui";
import { useAuth } from "./hooks/useAuth";
import { useSidebar } from "./hooks/useSidebar";
import { useRoute } from "./lib/route";
import { useTheme, type ThemePref } from "./lib/theme";
import { ConnectionBanner } from "./components/shell/ConnectionBanner";
import { HomeView, type ChatStart } from "./views/HomeView";
import { LoginPage } from "./views/LoginPage";

// Pages other than the chat load on first visit, keeping the first load small.
const ActivityView = lazy(() => import("./views/ActivityView").then((m) => ({ default: m.ActivityView })));
const IntegrationsView = lazy(() => import("./views/IntegrationsView").then((m) => ({ default: m.IntegrationsView })));
const MemoryView = lazy(() => import("./views/MemoryView").then((m) => ({ default: m.MemoryView })));
const FilesView = lazy(() => import("./views/FilesView").then((m) => ({ default: m.FilesView })));
const SchedulesView = lazy(() => import("./views/SchedulesView").then((m) => ({ default: m.SchedulesView })));
const ProfileView = lazy(() => import("./views/ProfileView").then((m) => ({ default: m.ProfileView })));
const CommandPalette = lazy(() => import("./components/shell/CommandPalette").then((m) => ({ default: m.CommandPalette })));

/** Light and dark fade into each other instead of flashing. */
function crossFade(change: () => void) {
  if (!document.startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) change();
  else document.startViewTransition(() => flushSync(change));
}

export default function App() {
  const { user, loading } = useAuth();
  const { pref, setPref } = useTheme();
  const theme = { pref, setPref: (p: ThemePref) => crossFade(() => setPref(p)) };
  if (loading)
    return (
      <div className="flex h-full animate-fade-in items-center justify-center">
        <Spinner className="text-fg-subtle" size={15} />
      </div>
    );
  return user ? <Workspace theme={theme} /> : <LoginPage />;
}

function Workspace({ theme }: { theme: ReturnType<typeof useTheme> }) {
  const { user, logout } = useAuth();
  const toast = useToast();
  const { route, navigate } = useRoute();
  const [threads, setThreads] = useState<Thread[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [servers, setServers] = useState<ServerStatus[]>([]);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [models, setModels] = useState<{ default: string | null; options: ModelOption[] }>({ default: null, options: [] });
  const activeId = route.view === "chat" ? route.threadId : null;
  const sidebar = useSidebar();
  const toggleSidebar = sidebar.toggle;
  const [drawer, setDrawer] = useState(false);
  const [palette, setPalette] = useState(false);
  // Close the drawer whenever the view changes (a conversation or page was picked).
  useEffect(() => setDrawer(false), [route]);

  // A list requested before a local change (a new chat) must not overwrite it when it arrives
  // later: that dropped the new chat and switched to another conversation.
  const listSeq = useRef(0);
  const loadThreads = useCallback(() => {
    const seq = ++listSeq.current;
    return api.threads().then((ts) => {
      if (seq === listSeq.current) setThreads(ts);
      setLoaded(true);
    });
  }, []);
  const loadTools = useCallback(() => {
    void api.servers().then(setServers).catch(() => undefined);
    return api.tools().then(setTools).catch(() => setTools([]));
  }, []);

  useEffect(() => {
    void loadThreads().catch(() => setLoaded(true));
    void loadTools();
    api.models().then(setModels).catch(() => undefined);
  }, [loadThreads, loadTools]);

  // Scheduled tasks start conversations by themselves: look for them now and then.
  useEffect(() => {
    const timer = setInterval(() => void loadThreads().catch(() => undefined), 30_000);
    return () => clearInterval(timer);
  }, [loadThreads]);

  // Opening a conversation marks it read on the server; mirror that right away.
  useEffect(() => {
    setThreads((ts) => (ts.some((t) => t.id === activeId && t.unread) ? ts.map((t) => (t.id === activeId ? { ...t, unread: false } : t)) : ts));
  }, [activeId]);

  const unread = threads.filter((t) => t.unread && t.id !== activeId).length;
  useEffect(() => {
    document.title = unread ? `(${unread}) Hugo` : "Hugo";
  }, [unread]);

  const toolMap = useMemo(() => new Map(tools.map((t) => [t.name, t])), [tools]);
  const active = threads.find((t) => t.id === activeId);
  const connected = useMemo(() => servers.filter((s) => s.state === "connected").map((s) => s.name), [servers]);
  const integrationsAlert: Tone | null = servers.some((s) => s.state === "failed")
    ? "danger"
    : servers.some((s) => s.state === "needs_auth" && s.oauth) // a sign-in that expired, not one never made
      ? "warn"
      : null;

  const openThread = useCallback((id: string, replace = false) => navigate({ view: "chat", threadId: id }, replace), [navigate]);

  // Chats made here are known to be empty: they open ready to type, without a loading state.
  const created = useRef(new Set<string>());
  // What a chat made from the home page starts with, until its view has taken it.
  const starts = useRef(new Map<string, ChatStart>());
  const [homeModel, setHomeModel] = useState<string | null | undefined>(undefined); // undefined = the last one picked
  async function newThread(start?: ChatStart): Promise<boolean> {
    try {
      const t = await api.createThread(start && homeModel !== undefined ? homeModel : preferredModel(models.options, models.default));
      created.current.add(t.id);
      if (start) starts.current.set(t.id, start);
      listSeq.current++; // lists already on their way predate this chat
      setThreads((ts) => [t, ...ts.filter((x) => x.id !== t.id)]);
      openThread(t.id);
      return true;
    } catch (e) {
      toast.show(`Couldn't start a chat: ${e instanceof Error ? e.message : String(e)}`, { kind: "error" });
      return false;
    }
  }

  const newRef = useRef(newThread);
  newRef.current = newThread;
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const mod = e.metaKey || e.ctrlKey;
      if (!mod) return;
      const k = e.key.toLowerCase();
      if (k === "k") {
        e.preventDefault();
        setPalette((o) => !o);
      } else if (k === "b" && !e.shiftKey) {
        e.preventDefault();
        toggleSidebar();
      } else if (k === "o" && e.shiftKey) {
        e.preventDefault();
        void newRef.current();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);

  function nav(k: NavKey) {
    navigate(k === "integrations" ? { view: "integrations", server: null } : { view: k });
  }

  // A conversation in the URL that isn't there (deleted, or an old link): back to the home page.
  useEffect(() => {
    if (route.view !== "chat" || !loaded) return;
    if (activeId && !threads.some((t) => t.id === activeId)) navigate({ view: "chat", threadId: null }, true);
  }, [route.view, threads, activeId, loaded, navigate]);

  if (!user) return null;
  const sidebarFor = (mobile: boolean) => (
    <Sidebar
      collapsed={!mobile && sidebar.collapsed}
      width={mobile ? undefined : sidebar.width}
      onToggleCollapse={mobile ? undefined : toggleSidebar}
        threads={threads}
        loaded={loaded}
        activeId={activeId}
        runningId={runningId}
        user={user}
        current={route.view === "chat" ? null : route.view}
        integrationsAlert={integrationsAlert}
        theme={theme.pref}
        onTheme={theme.setPref}
        onSelect={(id) => {
          openThread(id);
        }}
        onNew={() => void newThread()}
        onHome={() => navigate({ view: "chat", threadId: null })}
        onRename={async (id, title) => {
          try {
            await api.renameThread(id, title);
            void loadThreads();
          } catch (e) {
            toast.show(`Rename failed: ${e instanceof Error ? e.message : String(e)}`, { kind: "error" });
          }
        }}
        onDelete={async (id) => {
          try {
            await api.deleteThread(id);
            if (id === activeId) navigate({ view: "chat", threadId: null }, true);
            void loadThreads();
            toast.show("Conversation deleted", { kind: "success" });
          } catch (e) {
            toast.show(`Delete failed: ${e instanceof Error ? e.message : String(e)}`, { kind: "error" });
          }
        }}
        onLogout={logout}
        onNav={nav}
        onOpenPalette={() => setPalette(true)}
      />
  );
  return (
    <ShellContext value={{ openSidebar: () => setDrawer(true), newChat: () => void newThread() }}>
    <div className="flex h-full bg-bg">
      <div className="relative hidden md:flex">
        {sidebarFor(false)}
        <SidebarGrip panel={sidebar} />
      </div>
      {drawer && (
        <div className="fixed inset-0 z-40 md:hidden">
          <div className="absolute inset-0 animate-fade-in bg-overlay" onClick={() => setDrawer(false)} aria-hidden />
          <div className="relative h-full w-[290px] max-w-[85vw] animate-slide-in-left shadow-[var(--shadow-pop)] [&>aside]:w-full">{sidebarFor(true)}</div>
        </div>
      )}
      <main className="flex min-w-0 flex-1 flex-col">
        <ConnectionBanner />
        <div className="flex min-h-0 flex-1">
          <Suspense
            fallback={
              <div className="flex flex-1 items-center justify-center">
                <Spinner className="text-fg-subtle" />
              </div>
            }
          >
            {route.view === "integrations" ? (
              <IntegrationsView
                tools={tools}
                isAdmin={user.is_admin}
                selected={route.server}
                onSelect={(server) => navigate({ view: "integrations", server }, true)}
                onChanged={loadTools}
              />
            ) : route.view === "activity" ? (
              <ActivityView isAdmin={user.is_admin} onOpenThread={(id) => openThread(id)} />
            ) : route.view === "schedules" ? (
              // a scheduled run's conversation may be newer than the loaded list
              <SchedulesView onOpenThread={(id) => void loadThreads().then(() => openThread(id))} />
            ) : route.view === "memory" ? (
              <MemoryView />
            ) : route.view === "profile" ? (
              <ProfileView theme={theme.pref} onTheme={theme.setPref} onOpenMemory={() => nav("memory")} />
            ) : route.view === "files" ? (
              <FilesView threads={threads} onOpenThread={(id) => openThread(id)} />
            ) : active ? (
              <ChatView
                key={active.id}
                threadId={active.id}
                title={active.title}
                fresh={created.current.has(active.id)}
                start={starts.current.get(active.id)}
                model={active.model}
                models={models.options}
                defaultModel={models.default}
                onModelChange={async (model) => {
                  const t = await api.setThreadModel(active.id, model);
                  setThreads((ts) => ts.map((x) => (x.id === t.id ? { ...x, model: t.model } : x)));
                }}
                tools={toolMap}
                connected={connected}
                onOpenIntegrations={() => navigate({ view: "integrations", server: null })}
                onRunningChange={(running) => setRunningId((cur) => (running ? active.id : cur === active.id ? null : cur))}
                onRunFinished={() => {
                  starts.current.delete(active.id); // opened again later, it must not be sent again
                  void loadThreads();
                }}
              />
            ) : loaded && !activeId ? (
              <HomeView
                connected={connected}
                toolCount={tools.length}
                models={models.options}
                defaultModel={models.default}
                model={homeModel === undefined ? preferredModel(models.options, models.default) : homeModel}
                onModelChange={async (m) => setHomeModel(m)}
                onStart={newThread}
                onOpenIntegrations={() => navigate({ view: "integrations", server: null })}
              />
            ) : (
              <div className="flex flex-1 items-center justify-center">
                <Spinner className="text-fg-subtle" />
              </div>
            )}
          </Suspense>
        </div>
      </main>
      <Suspense fallback={null}>
      <CommandPalette
        open={palette}
        onOpenChange={setPalette}
        threads={threads}
        servers={servers}
        models={models.options}
        currentModel={active ? (active.model ?? models.default) : null}
        canSwitchModel={!!active && runningId !== active.id}
        onNewChat={() => void newThread()}
        onOpenThread={(id) => {
          openThread(id);
        }}
        onNav={nav}
        onOpenIntegration={(name) => {
          navigate({ view: "integrations", server: name });
        }}
        onTheme={theme.setPref}
        onModel={async (id) => {
          if (!active) return;
          try {
            const t = await api.setThreadModel(active.id, id === models.default ? null : id);
            setThreads((ts) => ts.map((x) => (x.id === t.id ? { ...x, model: t.model } : x)));
            toast.show(`Model: ${models.options.find((m) => m.id === id)?.label ?? id}`, { kind: "success" });
          } catch (e) {
            toast.show(`Couldn't switch model: ${e instanceof Error ? e.message : String(e)}`, { kind: "error" });
          }
        }}
        onToggleSidebar={() => (window.matchMedia("(min-width: 768px)").matches ? toggleSidebar() : setDrawer((d) => !d))}
      />
      </Suspense>
    </div>
    </ShellContext>
  );
}
