import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AlertTriangle, Bot, User } from "lucide-react";
import type { ChatMessage } from "../types/rag";
import { CitationPanel } from "./CitationPanel";

interface MessageBubbleProps {
  message: ChatMessage;
}

export function MessageBubble({ message }: MessageBubbleProps) {
  const isUser = message.role === "user";

  return (
    <article className={`message-row ${isUser ? "user" : "assistant"}`}>
      <div className="message-bubble">
        {!isUser && (
          <div className="message-meta">
            <span style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem", fontWeight: 600 }}>
              <Bot size={14} aria-hidden="true" />
              Assistant
            </span>
            {message.model && <span className="badge">{message.model}</span>}
            {typeof message.latency_ms === "number" && (
              <span>{(message.latency_ms / 1000).toFixed(2)}s</span>
            )}
          </div>
        )}

        {isUser ? (
          <div style={{ display: "flex", alignItems: "flex-start", gap: "0.45rem" }}>
            <User size={15} aria-hidden="true" style={{ marginTop: "0.2rem", flexShrink: 0 }} />
            <div style={{ whiteSpace: "pre-wrap" }}>{message.content}</div>
          </div>
        ) : (
          <div className="markdown-body">
            <Markdown remarkPlugins={[remarkGfm]}>{message.content}</Markdown>
          </div>
        )}

        {!isUser && message.warnings && message.warnings.length > 0 && (
          <div className="banner banner-warning" style={{ marginTop: "0.75rem" }} role="status">
            <div>
              <strong>
                <AlertTriangle
                  size={14}
                  aria-hidden="true"
                  style={{ verticalAlign: "-2px", marginRight: "0.35rem" }}
                />
                Citation Audit Warnings
              </strong>
              <ul style={{ margin: "0.35rem 0 0 1.1rem", padding: 0 }}>
                {message.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </div>
          </div>
        )}

        {!isUser && message.trace && message.trace.length > 0 && (
          <details style={{ marginTop: "0.75rem", fontSize: "0.84rem" }}>
            <summary style={{ cursor: "pointer", fontWeight: 600 }}>
              Agent Tool Trace ({message.trace.length} calls)
            </summary>
            <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem", marginTop: "0.5rem" }}>
              {message.trace.map((step, idx) => (
                <div
                  key={`${step.hop}-${step.tool}-${idx}`}
                  style={{
                    padding: "0.6rem",
                    borderRadius: "var(--radius-sm)",
                    border: "1px solid var(--border-color)",
                    background: "var(--bg-elevated)",
                  }}
                >
                  <div style={{ fontWeight: 600, marginBottom: "0.25rem" }}>
                    Hop {step.hop} — <code>{step.tool}</code>
                  </div>
                  <pre style={{ margin: 0, fontSize: "0.76rem", overflowX: "auto" }}>
                    {JSON.stringify(step.args)}
                  </pre>
                </div>
              ))}
            </div>
          </details>
        )}

        {!isUser && message.citations && <CitationPanel citations={message.citations} />}
      </div>
    </article>
  );
}
