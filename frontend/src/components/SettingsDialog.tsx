import { useEffect, useRef, useState } from "react";
import { Eye, EyeOff, X } from "lucide-react";
import type { LLMSettings, WorkspaceStatus } from "../types/rag";

interface SettingsDialogProps {
  open: boolean;
  settings: LLMSettings;
  workspace: WorkspaceStatus | null;
  onClose: () => void;
  onSave: (next: LLMSettings) => void;
}

const PRESETS: Record<string, { baseUrl: string; model: string }> = {
  openai: {
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
  },
  gemini: {
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai/",
    model: "gemini-2.5-pro",
  },
  groq: {
    baseUrl: "https://api.groq.com/openai/v1",
    model: "llama-3.3-70b-versatile",
  },
  openrouter: {
    baseUrl: "https://openrouter.ai/api/v1",
    model: "openai/gpt-4o-mini",
  },
};

export function SettingsDialog({
  open,
  settings,
  workspace,
  onClose,
  onSave,
}: SettingsDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState<LLMSettings>(settings);
  const [showKey, setShowKey] = useState(false);

  useEffect(() => {
    setDraft(settings);
  }, [settings, open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  // Light-dismiss fallback for browsers without <dialog closedby="any">
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;

    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };
    const onDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) dialog.close();
    };
    dialog.addEventListener("pointerdown", onDown);
    dialog.addEventListener("pointerup", onUp);
    return () => {
      dialog.removeEventListener("pointerdown", onDown);
      dialog.removeEventListener("pointerup", onUp);
    };
  }, []);

  function handleProviderChange(provider: string) {
    const preset = PRESETS[provider];
    setDraft((prev) => ({
      ...prev,
      provider,
      baseUrl: preset ? preset.baseUrl : prev.baseUrl,
      model: preset ? preset.model : prev.model,
    }));
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    onSave(draft);
    onClose();
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="settings-title"
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={onClose}
    >
      <form className="dialog-inner" onSubmit={handleSubmit}>
        <div className="dialog-header">
          <h1 id="settings-title" className="dialog-title">
            Model &amp; Retrieval Settings
          </h1>
          <button
            type="button"
            className="btn btn-icon"
            onClick={onClose}
            aria-label="Close settings"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <div className="field-group">
          <label htmlFor="provider-select" className="field-label">
            LLM Provider
          </label>
          <select
            id="provider-select"
            name="provider"
            className="field-input"
            value={draft.provider}
            onChange={(e) => handleProviderChange(e.target.value)}
          >
            <option value="openai">OpenAI</option>
            <option value="gemini">Google Gemini (OpenAI Endpoint)</option>
            <option value="groq">Groq</option>
            <option value="openrouter">OpenRouter</option>
          </select>
        </div>

        <div className="field-group">
          <label htmlFor="base-url-input" className="field-label">
            API Base URL
          </label>
          <input
            id="base-url-input"
            name="baseUrl"
            type="url"
            className="field-input"
            value={draft.baseUrl}
            onChange={(e) => setDraft({ ...draft, baseUrl: e.target.value })}
            required
          />
        </div>

        <div className="field-group">
          <label htmlFor="model-name-input" className="field-label">
            Model Name
          </label>
          <input
            id="model-name-input"
            name="model"
            type="text"
            className="field-input"
            value={draft.model}
            onChange={(e) => setDraft({ ...draft, model: e.target.value })}
            required
          />
        </div>

        <div className="field-group">
          <label htmlFor="api-key-input" className="field-label">
            Session API Key (Optional)
          </label>
          <div style={{ display: "flex", gap: "0.4rem" }}>
            <input
              id="api-key-input"
              name="apiKey"
              type={showKey ? "text" : "password"}
              className="field-input"
              autoComplete="off"
              placeholder={
                workspace?.has_env_api_key
                  ? "Using server .env key (leave blank to keep)"
                  : "Leave blank for retrieval-only mode"
              }
              value={draft.apiKey}
              onChange={(e) => setDraft({ ...draft, apiKey: e.target.value })}
              aria-describedby="api-key-help"
            />
            <button
              type="button"
              className="btn btn-icon"
              aria-pressed={showKey}
              aria-label={showKey ? "Hide API key" : "Show API key"}
              onClick={() => setShowKey((v) => !v)}
            >
              {showKey ? (
                <EyeOff size={16} aria-hidden="true" />
              ) : (
                <Eye size={16} aria-hidden="true" />
              )}
            </button>
          </div>
          <span id="api-key-help" className="field-hint">
            Kept only in browser memory for this session and never saved to disk.
          </span>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.75rem" }}>
          <div className="field-group">
            <label htmlFor="topk-input" className="field-label">
              Top-K Passages
            </label>
            <input
              id="topk-input"
              name="topK"
              type="number"
              min={1}
              max={15}
              className="field-input"
              value={draft.topK}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  topK: Math.min(15, Math.max(1, Number(e.target.value) || 6)),
                })
              }
            />
          </div>

          <div className="field-group">
            <label htmlFor="maxhops-input" className="field-label">
              Max Agent Hops
            </label>
            <input
              id="maxhops-input"
              name="maxHops"
              type="number"
              min={4}
              max={20}
              className="field-input"
              value={draft.maxHops}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  maxHops: Math.min(20, Math.max(4, Number(e.target.value) || 10)),
                })
              }
            />
          </div>
        </div>

        <div className="dialog-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" autoFocus>
            Save Settings
          </button>
        </div>
      </form>
    </dialog>
  );
}
