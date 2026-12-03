"""Pydantic schemas for the RAG REST API."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class DocumentInfo(BaseModel):
    name: str
    relative_path: str
    extension: str
    size_bytes: int
    modified_at: str
    source_type: str
    chunk_count: int = 0
    deletable: bool = True


class IndexStats(BaseModel):
    tables_indexed: int = 0
    chunks_indexed: int = 0
    raw_log_files: int = 0
    total_files: int = 0
    unsupported_files: list[str] = Field(default_factory=list)
    failed_files: list[str] = Field(default_factory=list)


class WorkspaceStatus(BaseModel):
    active_source: Literal["uploads", "sample", "custom"]
    dataset_dir: str
    sample_dataset_available: bool
    indexed: bool
    stats: IndexStats
    has_env_api_key: bool
    default_provider: str
    default_base_url: str
    default_model: str
    max_upload_mb: int


class UploadFileResult(BaseModel):
    filename: str
    size_bytes: int
    status: Literal["uploaded", "skipped"]
    reason: str | None = None


class UploadResponse(BaseModel):
    results: list[UploadFileResult]
    workspace: WorkspaceStatus


class SwitchWorkspaceRequest(BaseModel):
    target: Literal["uploads", "sample"]


class Citation(BaseModel):
    id: str
    index: int
    filename: str
    locator: str
    source_type: str
    excerpt: str
    score: float = 0.0


class TraceStep(BaseModel):
    hop: int
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    output: str


class ChatMessageInput(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=12000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    mode: Literal["standard", "agent"] = "standard"
    top_k: int = Field(default=6, ge=1, le=15)
    max_hops: int = Field(default=10, ge=4, le=20)
    source_filter: str = ""
    history: list[ChatMessageInput] = Field(default_factory=list)
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class ChatResponse(BaseModel):
    answer: str
    mode: Literal["standard", "agent"]
    used_llm: bool
    model: str
    citations: list[Citation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    latency_ms: int
