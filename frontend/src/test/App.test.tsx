import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const mockWorkspace = {
  active_source: "uploads" as const,
  dataset_dir: "/tmp/uploads",
  sample_dataset_available: false,
  indexed: true,
  stats: {
    tables_indexed: 1,
    chunks_indexed: 4,
    raw_log_files: 1,
    total_files: 1,
    unsupported_files: [],
    failed_files: [],
  },
  has_env_api_key: false,
  default_provider: "openai",
  default_base_url: "https://api.openai.com/v1",
  default_model: "gpt-4o-mini",
  max_upload_mb: 25,
};

const mockDocs = [
  {
    name: "policy.md",
    relative_path: "policy.md",
    extension: ".md",
    size_bytes: 1024,
    modified_at: "2026-12-03T08:00:00Z",
    source_type: "markdown",
    chunk_count: 4,
    deletable: true,
  },
];

describe("RAGQuest Dashboard", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/workspace")) {
          return new Response(JSON.stringify(mockWorkspace), { status: 200 });
        }
        if (url.endsWith("/api/documents")) {
          return new Response(JSON.stringify(mockDocs), { status: 200 });
        }
        if (url.endsWith("/api/chat") && init?.method === "POST") {
          return new Response(
            JSON.stringify({
              answer: "Retention period is 90 days [1].",
              mode: "standard",
              used_llm: true,
              model: "gpt-4o-mini",
              citations: [
                {
                  id: "doc_0",
                  index: 1,
                  filename: "policy.md",
                  locator: "lines 1-20",
                  source_type: "text",
                  excerpt: "L1: Retention period is 90 days for audit logs.",
                  score: 0.92,
                },
              ],
              warnings: [],
              trace: [],
              latency_ms: 42,
            }),
            { status: 200 }
          );
        }
        return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
      })
    );
  });

  it("renders workspace documents and sends a question with citations", async () => {
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("policy.md")).toBeInTheDocument();
    });

    const input = screen.getByLabelText(/ask a question about your uploaded documents/i);
    fireEvent.change(input, { target: { value: "What is the retention period?" } });
    fireEvent.click(screen.getByRole("button", { name: /ask/i }));

    await waitFor(() => {
      expect(screen.getByText("Retention period is 90 days [1].")).toBeInTheDocument();
      expect(screen.getByText(/Sources Cited \(1\)/i)).toBeInTheDocument();
      expect(screen.getByText(/Locator: lines 1-20/i)).toBeInTheDocument();
    });
  });

  it("filters documents in the sidebar", async () => {
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("policy.md")).toBeInTheDocument();
    });

    const search = screen.getByLabelText(/filter indexed documents/i);
    fireEvent.change(search, { target: { value: "nonexistent" } });

    expect(screen.getByText(/no documents match your filter/i)).toBeInTheDocument();
  });
});
