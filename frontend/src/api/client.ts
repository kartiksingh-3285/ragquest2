import type {
  ChatMessage,
  ChatResponse,
  DocumentInfo,
  LLMSettings,
  UploadResponse,
  WorkspaceStatus,
} from "../types/rag";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data.detail) detail = data.detail;
    } catch {
      const text = await res.text();
      if (text) detail = text;
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  getWorkspace: () => request<WorkspaceStatus>("/api/workspace"),

  switchWorkspace: (target: "uploads" | "sample") =>
    request<WorkspaceStatus>("/api/workspace/switch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target }),
    }),

  rebuildIndex: () =>
    request<WorkspaceStatus>("/api/index/rebuild", {
      method: "POST",
    }),

  listDocuments: () => request<DocumentInfo[]>("/api/documents"),

  uploadDocuments: (files: File[]) => {
    const form = new FormData();
    for (const file of files) {
      form.append("files", file);
    }
    return request<UploadResponse>("/api/documents/upload", {
      method: "POST",
      body: form,
    });
  },

  deleteDocument: (relativePath: string) =>
    request<WorkspaceStatus>(`/api/documents/${encodeURIComponent(relativePath)}`, {
      method: "DELETE",
    }),

  askQuestion: (params: {
    question: string;
    mode: "standard" | "agent";
    sourceFilter: string;
    history: ChatMessage[];
    settings: LLMSettings;
  }) =>
    request<ChatResponse>("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: params.question,
        mode: params.mode,
        top_k: params.settings.topK,
        max_hops: params.settings.maxHops,
        source_filter: params.sourceFilter,
        history: params.history.slice(-6).map((m) => ({
          role: m.role,
          content: m.content,
        })),
        provider: params.settings.provider,
        base_url: params.settings.baseUrl,
        model: params.settings.model,
        api_key: params.settings.apiKey || undefined,
      }),
    }),
};
