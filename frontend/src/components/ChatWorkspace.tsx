import { useEffect, useRef, useState } from "react";
import { RotateCcw, Send, Trash2 } from "lucide-react";
import type { ChatMessage, WorkspaceStatus } from "../types/rag";
import { MessageBubble } from "./MessageBubble";

interface ChatWorkspaceProps {
  workspace: WorkspaceStatus | null;
  messages: ChatMessage[];
  loading: boolean;
  error: string | null;
  mode: "standard" | "agent";
  sourceFilter: string;
  onModeChange: (mode: "standard" | "agent") => void;
  onSourceFilterChange: (filter: string) => void;
  onSendMessage: (question: string) => Promise<void>;
  onRetryLast: () => Promise<void>;
  onClearChat: () => void;
}

const SAMPLE_PROMPTS = [
  {
    title: "Payout & DMCA Compliance Audit",
    text: "Audit payout PAY-8801 and creator CR-208 against MWI_Creator_Monetization_Policy_v4.pdf and emails.",
  },
  {
    title: "Cloud ACL Modification Trace",
    text: "Investigate the S3 bucket ACL modification in cloud_acl_audit.json around line 7108 and check role permissions.",
  },
  {
    title: "Policy Drift Across Minutes",
    text: "Were any monetization thresholds or retention rules in MWI_Creator_Monetization_Policy_v4.pdf amended in Town Hall minutes?",
  },
];

const UPLOAD_PROMPTS = [
  {
    title: "Summarize Key Findings",
    text: "Summarize the main topics, rules, and key takeaways across the uploaded documents with citations.",
  },
  {
    title: "Cross-Document Comparison",
    text: "Identify any dates, thresholds, action items, or discrepancies mentioned across my uploaded files.",
  },
  {
    title: "Fact Lookup with Sources",
    text: "What specific numbers, entities, or requirements are defined in the uploaded documents?",
  },
];

export function ChatWorkspace({
  workspace,
  messages,
  loading,
  error,
  mode,
  sourceFilter,
  onModeChange,
  onSourceFilterChange,
  onSendMessage,
  onRetryLast,
  onClearChat,
}: ChatWorkspaceProps) {
  const [input, setInput] = useState("");
  const scrollEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const prompts =
    workspace?.active_source === "sample" ? SAMPLE_PROMPTS : UPLOAD_PROMPTS;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || loading) return;
    setInput("");
    await onSendMessage(trimmed);
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      const trimmed = input.trim();
      if (trimmed && !loading) {
        setInput("");
        void onSendMessage(trimmed);
      }
    }
  }

  return (
    <main id="main-content" className="chat-main" tabIndex={-1}>
      <div className="chat-toolbar">
        <div className="toolbar-group">
          <label htmlFor="rag-mode-select" className="field-label">
            Mode
          </label>
          <select
            id="rag-mode-select"
            className="select-control"
            value={mode}
            onChange={(e) => onModeChange(e.target.value as "standard" | "agent")}
          >
            <option value="standard">Standard RAG (Fast Hybrid)</option>
            <option value="agent">Multi-Hop Agent (SQL + Logs + Docs)</option>
          </select>

          <label htmlFor="source-filter-select" className="field-label">
            Source Filter
          </label>
          <select
            id="source-filter-select"
            className="select-control"
            value={sourceFilter}
            onChange={(e) => onSourceFilterChange(e.target.value)}
          >
            <option value="">All Sources</option>
            <option value="pdf">PDF Documents</option>
            <option value="docx">Word (.docx)</option>
            <option value="text">Markdown / Text</option>
            <option value="json">JSON / JSONL</option>
            <option value="emails">Emails</option>
            <option value="slack">Slack</option>
          </select>
        </div>

        <button
          type="button"
          className="btn"
          onClick={onClearChat}
          disabled={messages.length === 0 || loading}
        >
          <Trash2 size={14} aria-hidden="true" />
          <span>Clear Chat</span>
        </button>
      </div>

      <div className="chat-scroll">
        {messages.length === 0 ? (
          <section className="empty-state" aria-label="Getting started">
            <h2 className="empty-title">Ask questions grounded in your documents</h2>
            <p className="empty-copy">
              Upload PDFs, Word files, Markdown, CSV/Excel sheets, JSON logs, or SQLite databases in
              the sidebar. Answers include verifiable source citations with exact page, section, or
              line locators.
            </p>

            <div className="prompt-grid">
              {prompts.map((p) => (
                <button
                  key={p.title}
                  type="button"
                  className="prompt-card"
                  onClick={() => void onSendMessage(p.text)}
                  disabled={loading}
                >
                  <span className="prompt-card-title">{p.title}</span>
                  <span className="prompt-card-text">{p.text}</span>
                </button>
              ))}
            </div>
          </section>
        ) : (
          messages.map((msg) => <MessageBubble key={msg.id} message={msg} />)
        )}

        {loading && (
          <div className="message-row assistant" role="status" aria-live="polite">
            <div className="message-bubble">
              <div className="message-meta">
                <span>Retrieving evidence &amp; generating answer...</span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                <div className="skeleton-line" style={{ width: "85%" }} />
                <div className="skeleton-line" style={{ width: "68%" }} />
                <div className="skeleton-line" style={{ width: "52%" }} />
              </div>
            </div>
          </div>
        )}

        {error && (
          <div className="message-row" role="alert">
            <div className="banner banner-error">
              <span>{error}</span>
              <button type="button" className="btn" onClick={() => void onRetryLast()}>
                <RotateCcw size={14} aria-hidden="true" />
                <span>Retry</span>
              </button>
            </div>
          </div>
        )}

        <div ref={scrollEndRef} />
      </div>

      <div className="composer-wrap">
        <form className="composer-form" onSubmit={handleSubmit}>
          <label htmlFor="chat-input" className="visually-hidden">
            Ask a question about your uploaded documents
          </label>
          <textarea
            id="chat-input"
            name="question"
            className="composer-textarea"
            rows={2}
            placeholder="Ask a question about your documents (Enter to send, Shift+Enter for new line)..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <button
            type="submit"
            className="btn btn-primary"
            disabled={loading || !input.trim()}
          >
            <Send size={15} aria-hidden="true" />
            <span>{loading ? "Thinking..." : "Ask"}</span>
          </button>
        </form>
      </div>
    </main>
  );
}
