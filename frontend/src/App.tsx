import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api/client";
import type { ModelOption, Thread, ToolInfo } from "./api/types";
import { ChatView } from "./components/ChatView";
import { preferredModel } from "./components/ModelPicker";
import { LoginPage } from "./components/LoginPage";
import { ActivityPanel } from "./components/ActivityPanel";
import { MemoryPanel } from "./components/MemoryPanel";
import { SchedulesPanel } from "./components/SchedulesPanel";
import { ServersPanel } from "./components/ServersPanel";
import { Sidebar } from "./components/Sidebar";
import { Spinner } from "./components/ui";
import { useAuth } from "./hooks/useAuth";

export default function App() {
  const { user, loading } = useAuth();
  if (loading)
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner />
      </div>
    );
  return user ? <Workspace /> : <LoginPage />;
}

function Workspace() {
  const { user, logout } = useAuth();
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(() => location.hash.slice(1) || null);
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [showServers, setShowServers] = useState(false);
  const [showMemory, setShowMemory] = useState(false);
  const [showActivity, setShowActivity] = useState(false);
  const [showSchedules, setShowSchedules] = useState(false);

  // A list requested before a local change (a new chat) must not overwrite it when it arrives
  // later: that dropped the new chat and switched to another conversation.
  const listSeq = useRef(0);
  const loadThreads = useCallback(() => {
    const seq = ++listSeq.current;
    return api.threads().then((ts) => {
      if (seq === listSeq.current) setThreads(ts);
    });
  }, []);
  const loadTools = useCallback(() => api.tools().then(setTools).catch(() => setTools([])), []);
  const [models, setModels] = useState<{ default: string | null; options: ModelOption[] }>({ default: null, options: [] });

  useEffect(() => {
    void loadThreads();
    void loadTools();
    api.models().then(setModels).catch(() => undefined);
  }, [loadThreads, loadTools]);

  // Scheduled tasks start conversations by themselves: look for them now and then.
  useEffect(() => {
    const timer = setInterval(() => void loadThreads().catch(() => undefined), 30_000);
    return () => clearInterval(timer);
  }, [loadThreads]);

  useEffect(() => {
    if (activeId) history.replaceState(null, "", `#${activeId}`);
    // Opening a conversation marks it read on the server; mirror that right away.
    setThreads((ts) => (ts.some((t) => t.id === activeId && t.unread) ? ts.map((t) => (t.id === activeId ? { ...t, unread: false } : t)) : ts));
  }, [activeId]);

  const unread = threads.filter((t) => t.unread && t.id !== activeId).length;
  useEffect(() => {
    document.title = unread ? `(${unread}) Nexus` : "Nexus";
  }, [unread]);

  const toolMap = useMemo(() => new Map(tools.map((t) => [t.name, t])), [tools]);
  const active = threads.find((t) => t.id === activeId);

  async function newThread() {
    const t = await api.createThread(preferredModel(models.options, models.default));
    listSeq.current++; // lists already on their way predate this chat
    setThreads((ts) => [t, ...ts.filter((x) => x.id !== t.id)]);
    setActiveId(t.id);
  }

  // Land on a conversation: the one in the URL, the latest, or a fresh one.
  useEffect(() => {
    if (threads.length && (!activeId || !threads.some((t) => t.id === activeId))) setActiveId(threads[0]!.id);
  }, [threads, activeId]);

  if (!user) return null;
  return (
    <div className="flex h-full">
      <Sidebar
        threads={threads}
        activeId={activeId}
        user={user}
        onSelect={setActiveId}
        onNew={newThread}
        onRename={async (id, title) => {
          await api.renameThread(id, title);
          void loadThreads();
        }}
        onDelete={async (id) => {
          await api.deleteThread(id);
          if (id === activeId) setActiveId(null);
          void loadThreads();
        }}
        onLogout={logout}
        onOpenActivity={() => setShowActivity(true)}
        onOpenSchedules={() => setShowSchedules(true)}
      />
      {active ? (
        <ChatView
          key={active.id}
          threadId={active.id}
          title={active.title}
          model={active.model}
          models={models.options}
          defaultModel={models.default}
          onModelChange={async (model) => {
            const t = await api.setThreadModel(active.id, model);
            setThreads((ts) => ts.map((x) => (x.id === t.id ? { ...x, model: t.model } : x)));
          }}
          tools={toolMap}
          onOpenServers={() => setShowServers(true)}
          onOpenMemory={() => setShowMemory(true)}
          onRunFinished={loadThreads}
        />
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 text-zinc-500">
          <p>Start a conversation to put your tools to work.</p>
          <button type="button" className="text-sm text-indigo-600 hover:underline" onClick={newThread}>
            New chat
          </button>
        </div>
      )}
      {showActivity && (
        <ActivityPanel
          isAdmin={user.is_admin}
          onClose={() => setShowActivity(false)}
          onOpenThread={(id) => {
            setActiveId(id);
            setShowActivity(false);
          }}
        />
      )}
      {showSchedules && (
        <SchedulesPanel
          onClose={() => setShowSchedules(false)}
          onOpenThread={(id) => {
            // a scheduled run's conversation may be newer than the loaded list
            void loadThreads().then(() => {
              setActiveId(id);
              setShowSchedules(false);
            });
          }}
        />
      )}
      {showMemory && <MemoryPanel onClose={() => setShowMemory(false)} />}
      {showServers && (
        <ServersPanel tools={tools} isAdmin={user.is_admin} onClose={() => setShowServers(false)} onChanged={loadTools} />
      )}
    </div>
  );
}
