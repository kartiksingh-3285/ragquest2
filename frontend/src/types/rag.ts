export interface DocumentInfo {
  name: string;
  relative_path: string;
  extension: string;
  size_bytes: number;
  modified_at: string;
  source_type: string;
  chunk_count: number;
  deletable: boolean;
}

export interface IndexStats {
  tables_indexed: number;
  chunks_indexed: number;
  raw_log_files: number;
  total_files: number;
  unsupported_files: string[];
  failed_files: string[];
}

export interface WorkspaceStatus {
  active_source: "uploads" | "sample" | "custom";
  dataset_dir: string;
  sample_dataset_available: boolean;
  indexed: boolean;
  stats: IndexStats;
  has_env_api_key: boolean;
  default_provider: string;
  default_base_url: string;
  default_model: string;
  max_upload_mb: number;
}

export interface UploadFileResult {
  filename: string;
  size_bytes: number;
  status: "uploaded" | "skipped";
  reason?: string | null;
}

export interface UploadResponse {
  results: UploadFileResult[];
  workspace: WorkspaceStatus;
}

export interface Citation {
  id: string;
  index: number;
  filename: string;
  locator: string;
  source_type: string;
  excerpt: string;
  score: number;
}

export interface TraceStep {
  hop: number;
  tool: string;
  args: Record<string, unknown>;
  output: string;
}

export interface ChatResponse {
  answer: string;
  mode: "standard" | "agent";
  used_llm: boolean;
  model: string;
  citations: Citation[];
  warnings: string[];
  trace: TraceStep[];
  latency_ms: number;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  warnings?: string[];
  trace?: TraceStep[];
  used_llm?: boolean;
  model?: string;
  latency_ms?: number;
}

export interface LLMSettings {
  provider: string;
  baseUrl: string;
  model: string;
  apiKey: string;
  topK: number;
  maxHops: number;
}
