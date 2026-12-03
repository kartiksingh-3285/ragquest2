import { useCallback, useEffect, useState } from "react";
import { api } from "./api/client";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { DocumentSidebar } from "./components/DocumentSidebar";
import { Header, type ThemePreference } from "./components/Header";
import { SettingsDialog } from "./components/SettingsDialog";
import type {
  ChatMessage,
  DocumentInfo,
  LLMSettings,
  UploadFileResult,
  WorkspaceStatus,
} from "./types/rag";

const DEFAULT_SETTINGS: LLMSettings = {
  provider: "openai",
  baseUrl: "https://api.openai.com/v1",
  model: "gpt-4o-mini",
  apiKey: "",
  topK: 6,
  maxHops: 10,
};

export function App() {
  const [workspace, setWorkspace] = useState<WorkspaceStatus | null>(null);
  const [documents, setDocuments] = useState<DocumentInfo[]>([]);
  const [loadingWorkspace, setLoadingWorkspace] = useState(true);
  const [uploading, setUploading] = useState(false);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [asking, setAsking] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [lastQuestion, setLastQuestion] = useState<string | null>(null);

  const [mode, setMode] = useState<"standard" | "agent">("standard");
  const [sourceFilter, setSourceFilter] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settings, setSettings] = useState<LLMSettings>(DEFAULT_SETTINGS);
  const [theme, setTheme] = useState<ThemePreference>("system");

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") {
      root.removeAttribute("data-theme");
    } else {
      root.setAttribute("data-theme", theme);
    }
  }, [theme]);

  const refreshWorkspace = useCallback(async () => {
    setLoadingWorkspace(true);
    try {
      const [ws, docs] = await Promise.all([api.getWorkspace(), api.listDocuments()]);
      setWorkspace(ws);
      setDocuments(docs);
      setSettings((prev) => ({
        ...prev,
        provider: prev.apiKey ? prev.provider : ws.default_provider,
        baseUrl: prev.apiKey ? prev.baseUrl : ws.default_base_url,
        model: prev.apiKey ? prev.model : ws.default_model,
      }));
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Failed to load workspace.");
    } finally {
      setLoadingWorkspace(false);
    }
  }, []);

  useEffect(() => {
    void refreshWorkspace();
  }, [refreshWorkspace]);

  function cycleTheme() {
    setTheme((prev) =>
      prev === "system" ? "light" : prev === "light" ? "dark" : "system"
    );
  }

  async function handleUploadFiles(files: File[]): Promise<UploadFileResult[]> {
    setUploading(true);
    try {
      const res = await api.uploadDocuments(files);
      setWorkspace(res.workspace);
      const docs = await api.listDocuments();
      setDocuments(docs);
      return res.results;
    } finally {
      setUploading(false);
    }
  }

  async function handleDeleteDocument(relativePath: string): Promise<void> {
    setLoadingWorkspace(true);
    try {
      const ws = await api.deleteDocument(relativePath);
      setWorkspace(ws);
      const docs = await api.listDocuments();
      setDocuments(docs);
    } finally {
      setLoadingWorkspace(false);
    }
  }

  async function handleSwitchWorkspace(target: "uploads" | "sample"): Promise<void> {
    setLoadingWorkspace(true);
    setChatError(null);
    try {
      const ws = await api.switchWorkspace(target);
      setWorkspace(ws);
      const docs = await api.listDocuments();
      setDocuments(docs);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Failed to switch workspace.");
    } finally {
      setLoadingWorkspace(false);
    }
  }

  async function handleRebuildIndex(): Promise<void> {
    setLoadingWorkspace(true);
    setChatError(null);
    try {
      const ws = await api.rebuildIndex();
      setWorkspace(ws);
      const docs = await api.listDocuments();
      setDocuments(docs);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Failed to rebuild index.");
    } finally {
      setLoadingWorkspace(false);
    }
  }

  async function handleSendMessage(question: string): Promise<void> {
    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: question,
    };
    const nextHistory = [...messages, userMsg];
    setMessages(nextHistory);
    setLastQuestion(question);
    setChatError(null);
    setAsking(true);

    try {
      const res = await api.askQuestion({
        question,
        mode,
        sourceFilter,
        history: messages,
        settings,
      });
      const assistantMsg: ChatMessage = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: res.answer,
        citations: res.citations,
        warnings: res.warnings,
        trace: res.trace,
        used_llm: res.used_llm,
        model: res.model,
        latency_ms: res.latency_ms,
      };
      setMessages([...nextHistory, assistantMsg]);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Failed to answer question.");
    } finally {
      setAsking(false);
    }
  }

  async function handleRetryLast(): Promise<void> {
    if (!lastQuestion || asking) return;
    setChatError(null);
    setAsking(true);
    try {
      const res = await api.askQuestion({
        question: lastQuestion,
        mode,
        sourceFilter,
        history: messages.slice(0, -1),
        settings,
      });
      const assistantMsg: ChatMessage = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: res.answer,
        citations: res.citations,
        warnings: res.warnings,
        trace: res.trace,
        used_llm: res.used_llm,
        model: res.model,
        latency_ms: res.latency_ms,
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Retry failed.");
    } finally {
      setAsking(false);
    }
  }

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link visually-hidden">
        Skip to chat workspace
      </a>

      <Header
        workspace={workspace}
        theme={theme}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((v) => !v)}
        onCycleTheme={cycleTheme}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <div className="workspace-body">
        <div
          className={`drawer-backdrop ${sidebarOpen ? "open" : ""}`}
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />

        <DocumentSidebar
          workspace={workspace}
          documents={documents}
          loading={loadingWorkspace}
          uploading={uploading}
          isOpen={sidebarOpen}
          onCloseMobile={() => setSidebarOpen(false)}
          onUploadFiles={handleUploadFiles}
          onDeleteDocument={handleDeleteDocument}
          onSwitchWorkspace={handleSwitchWorkspace}
          onRebuildIndex={handleRebuildIndex}
        />

        <ChatWorkspace
          workspace={workspace}
          messages={messages}
          loading={asking}
          error={chatError}
          mode={mode}
          sourceFilter={sourceFilter}
          onModeChange={setMode}
          onSourceFilterChange={setSourceFilter}
          onSendMessage={handleSendMessage}
          onRetryLast={handleRetryLast}
          onClearChat={() => {
            setMessages([]);
            setChatError(null);
            setLastQuestion(null);
          }}
        />
      </div>

      <SettingsDialog
        open={settingsOpen}
        settings={settings}
        workspace={workspace}
        onClose={() => setSettingsOpen(false)}
        onSave={setSettings}
      />
    </div>
  );
}

export default App;
