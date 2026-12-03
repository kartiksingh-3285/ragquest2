import { Menu, Moon, Settings, Sparkles, Sun, Monitor } from "lucide-react";
import type { WorkspaceStatus } from "../types/rag";

export type ThemePreference = "system" | "light" | "dark";

interface HeaderProps {
  workspace: WorkspaceStatus | null;
  theme: ThemePreference;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  onCycleTheme: () => void;
  onOpenSettings: () => void;
}

export function Header({
  workspace,
  theme,
  sidebarOpen,
  onToggleSidebar,
  onCycleTheme,
  onOpenSettings,
}: HeaderProps) {
  const ThemeIcon = theme === "dark" ? Moon : theme === "light" ? Sun : Monitor;
  const themeLabel =
    theme === "dark" ? "Dark theme" : theme === "light" ? "Light theme" : "System theme";

  const chunks = workspace?.stats.chunks_indexed ?? 0;
  const tables = workspace?.stats.tables_indexed ?? 0;
  const isReady = Boolean(workspace?.indexed && (chunks > 0 || tables > 0));

  return (
    <header className="app-header">
      <div className="header-left">
        <button
          type="button"
          className="btn btn-icon mobile-only"
          aria-label="Toggle document sidebar"
          aria-expanded={sidebarOpen}
          aria-controls="document-sidebar"
          onClick={onToggleSidebar}
        >
          <Menu size={18} aria-hidden="true" />
        </button>

        <div className="brand-mark" aria-hidden="true">
          <Sparkles size={18} />
        </div>

        <div>
          <h1 className="brand-title">RAGQuest</h1>
          <p className="brand-subtitle">
            Multi-source retrieval, hybrid search, and verified citations
          </p>
        </div>
      </div>

      <div className="header-actions">
        <div className="workspace-pill" role="status" aria-live="polite">
          <span className={`status-dot ${isReady ? "ready" : ""}`} aria-hidden="true" />
          <span>
            {workspace
              ? isReady
                ? `${chunks} chunks · ${tables} tables`
                : "No documents indexed"
              : "Connecting..."}
          </span>
        </div>

        <button
          type="button"
          className="btn"
          onClick={onCycleTheme}
          aria-label={`Switch theme (current: ${themeLabel})`}
        >
          <ThemeIcon size={16} aria-hidden="true" />
          <span>{themeLabel}</span>
        </button>

        <button
          type="button"
          className="btn"
          onClick={onOpenSettings}
          aria-label="Open model and retrieval settings"
        >
          <Settings size={16} aria-hidden="true" />
          <span>Settings</span>
        </button>
      </div>
    </header>
  );
}
