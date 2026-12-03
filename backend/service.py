"""Core RAG orchestration service for document management, retrieval, and Q&A."""

from __future__ import annotations

import os
import pickle
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

import chromadb
from openai import OpenAI

from agent import InvestigativeAgent
from backend.config import PROVIDER_DEFAULTS, Settings
from backend.schemas import (
    ChatRequest,
    ChatResponse,
    Citation,
    DocumentInfo,
    IndexStats,
    TraceStep,
    UploadFileResult,
    UploadResponse,
    WorkspaceStatus,
)
from ingest import ingest_dataset, tokenize
from verifier import HybridRerankerAndVerifier

SUPPORTED_EXTENSIONS = {
    ".db",
    ".sqlite",
    ".csv",
    ".tsv",
    ".xlsx",
    ".xls",
    ".pdf",
    ".docx",
    ".md",
    ".txt",
    ".log",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
}

STANDARD_RAG_PROMPT = """You are a precise Retrieval-Augmented Generation (RAG) assistant.
Answer the user's question using ONLY the provided retrieved document excerpts and schema context.

Rules:
1. Cite every factual claim inline using the source index tag like [1], [2], etc.
2. If multiple sources support a claim, cite all of them (e.g., [1][3]).
3. Never invent facts, numbers, dates, or file names that are not present in the context.
4. If the retrieved context does not contain enough information to answer the question, state clearly what is missing.
5. Format your response in clean, readable Markdown."""


def _infer_source_type(ext: str) -> str:
    mapping = {
        ".pdf": "pdf",
        ".docx": "docx",
        ".md": "markdown",
        ".txt": "text",
        ".log": "log",
        ".json": "json",
        ".jsonl": "jsonl",
        ".csv": "csv",
        ".tsv": "tsv",
        ".xlsx": "excel",
        ".xls": "excel",
        ".db": "sqlite",
        ".sqlite": "sqlite",
        ".yaml": "yaml",
        ".yml": "yaml",
    }
    return mapping.get(ext.lower(), "document")


def sanitize_filename(raw_name: str) -> str:
    """Return a safe single-segment filename or raise ValueError."""
    base = Path(raw_name).name.strip()
    if not base or base in {".", ".."} or base.startswith("."):
        raise ValueError("Invalid filename.")
    cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base).strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("Invalid filename after sanitization.")
    return cleaned


class RAGService:
    """Thread-safe service coordinating ingestion, vector/BM25 search, and RAG Q&A."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.active_dataset_dir: Path = self.settings.active_dataset_dir
        self._lock = threading.Lock()
        self._verifier: HybridRerankerAndVerifier | None = None

    def _get_verifier(self) -> HybridRerankerAndVerifier:
        if self._verifier is None:
            self._verifier = HybridRerankerAndVerifier()
        return self._verifier

    def _load_store(self) -> dict | None:
        store_path = self.settings.index_dir / "bm25_store.pkl"
        if not store_path.exists():
            return None
        try:
            with open(store_path, "rb") as f:
                return pickle.load(f)
        except Exception:
            return None

    def _count_tables(self) -> int:
        db_path = self.settings.index_dir / "workspace.db"
        if not db_path.exists():
            return 0
        conn = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            row = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
            ).fetchone()
            return int(row[0]) if row else 0
        except Exception:
            return 0
        finally:
            if conn is not None:
                conn.close()

    def _active_source_label(self) -> str:
        resolved = self.active_dataset_dir.resolve()
        if resolved == self.settings.upload_dir.resolve():
            return "uploads"
        if resolved == self.settings.sample_dataset_dir.resolve():
            return "sample"
        return "custom"

    def get_workspace_status(self) -> WorkspaceStatus:
        store = self._load_store()
        chroma_ok = (self.settings.index_dir / "chroma").exists()
        store_matches = bool(
            store
            and Path(store.get("dataset_dir", "")).resolve() == self.active_dataset_dir.resolve()
            and chroma_ok
        )

        if store_matches and store is not None:
            chunks = store.get("chunks", [])
            raw_files = store.get("raw_files", [])
            all_files = store.get("all_files", [])
            stats = IndexStats(
                tables_indexed=self._count_tables(),
                chunks_indexed=len(chunks),
                raw_log_files=len(raw_files),
                total_files=len(all_files),
                unsupported_files=store.get("unsupported_files", []),
                failed_files=store.get("failed_files", []),
            )
        else:
            file_count = (
                sum(1 for p in self.active_dataset_dir.rglob("*") if p.is_file())
                if self.active_dataset_dir.exists()
                else 0
            )
            stats = IndexStats(total_files=file_count)

        sample_available = (
            self.settings.sample_dataset_dir.exists()
            and self.settings.sample_dataset_dir.is_dir()
        )

        return WorkspaceStatus(
            active_source=self._active_source_label(),  # type: ignore[arg-type]
            dataset_dir=str(self.active_dataset_dir),
            sample_dataset_available=sample_available,
            indexed=store_matches,
            stats=stats,
            has_env_api_key=self.settings.has_env_api_key(),
            default_provider=self.settings.default_provider,
            default_base_url=self.settings.default_base_url,
            default_model=self.settings.default_model,
            max_upload_mb=self.settings.max_upload_mb,
        )

    def list_documents(self) -> list[DocumentInfo]:
        if not self.active_dataset_dir.exists():
            return []

        store = self._load_store()
        chunk_counts: dict[str, int] = {}
        if store and Path(store.get("dataset_dir", "")).resolve() == self.active_dataset_dir.resolve():
            for chunk in store.get("chunks", []):
                src = chunk.get("metadata", {}).get("source")
                if src:
                    chunk_counts[src] = chunk_counts.get(src, 0) + 1

        is_uploads = self._active_source_label() == "uploads"
        docs: list[DocumentInfo] = []
        for path in sorted(self.active_dataset_dir.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            rel = path.relative_to(self.active_dataset_dir).as_posix()
            stat = path.stat()
            mod_iso = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
            docs.append(
                DocumentInfo(
                    name=path.name,
                    relative_path=rel,
                    extension=path.suffix.lower(),
                    size_bytes=stat.st_size,
                    modified_at=mod_iso,
                    source_type=_infer_source_type(path.suffix),
                    chunk_count=chunk_counts.get(rel, 0),
                    deletable=is_uploads,
                )
            )
        return docs

    def rebuild_index(self) -> WorkspaceStatus:
        with self._lock:
            self.active_dataset_dir.mkdir(parents=True, exist_ok=True)
            ingest_dataset(str(self.active_dataset_dir), str(self.settings.index_dir))
        return self.get_workspace_status()

    def switch_workspace(self, target: str) -> WorkspaceStatus:
        with self._lock:
            if target == "uploads":
                self.settings.upload_dir.mkdir(parents=True, exist_ok=True)
                self.active_dataset_dir = self.settings.upload_dir
            elif target == "sample":
                if not self.settings.sample_dataset_dir.exists():
                    raise FileNotFoundError("Sample dataset directory is not available.")
                self.active_dataset_dir = self.settings.sample_dataset_dir
            else:
                raise ValueError(f"Unsupported workspace target: {target}")

            ingest_dataset(str(self.active_dataset_dir), str(self.settings.index_dir))
        return self.get_workspace_status()

    def save_uploads(self, files: list[tuple[str, bytes]]) -> UploadResponse:
        if not files:
            raise ValueError("No files were provided for upload.")

        max_bytes = self.settings.max_upload_mb * 1024 * 1024
        results: list[UploadFileResult] = []
        wrote_any = False

        with self._lock:
            self.settings.upload_dir.mkdir(parents=True, exist_ok=True)
            self.active_dataset_dir = self.settings.upload_dir

            for raw_name, content in files:
                try:
                    safe_name = sanitize_filename(raw_name)
                except ValueError as exc:
                    results.append(
                        UploadFileResult(
                            filename=Path(raw_name).name or "unknown",
                            size_bytes=len(content),
                            status="skipped",
                            reason=str(exc),
                        )
                    )
                    continue

                ext = Path(safe_name).suffix.lower()
                if ext not in SUPPORTED_EXTENSIONS:
                    results.append(
                        UploadFileResult(
                            filename=safe_name,
                            size_bytes=len(content),
                            status="skipped",
                            reason=f"Unsupported extension '{ext or '(none)'}'.",
                        )
                    )
                    continue

                if len(content) == 0:
                    results.append(
                        UploadFileResult(
                            filename=safe_name,
                            size_bytes=0,
                            status="skipped",
                            reason="File is empty.",
                        )
                    )
                    continue

                if len(content) > max_bytes:
                    results.append(
                        UploadFileResult(
                            filename=safe_name,
                            size_bytes=len(content),
                            status="skipped",
                            reason=f"File exceeds {self.settings.max_upload_mb} MB limit.",
                        )
                    )
                    continue

                dest = (self.settings.upload_dir / safe_name).resolve()
                if not str(dest).startswith(str(self.settings.upload_dir.resolve())):
                    results.append(
                        UploadFileResult(
                            filename=safe_name,
                            size_bytes=len(content),
                            status="skipped",
                            reason="Invalid destination path.",
                        )
                    )
                    continue

                dest.write_bytes(content)
                wrote_any = True
                results.append(
                    UploadFileResult(
                        filename=safe_name,
                        size_bytes=len(content),
                        status="uploaded",
                    )
                )

            if wrote_any:
                ingest_dataset(str(self.active_dataset_dir), str(self.settings.index_dir))

        return UploadResponse(results=results, workspace=self.get_workspace_status())

    def delete_document(self, relative_path: str) -> WorkspaceStatus:
        if self._active_source_label() != "uploads":
            raise PermissionError("Documents can only be deleted from the uploads workspace.")

        with self._lock:
            upload_root = self.settings.upload_dir.resolve()
            target = (upload_root / relative_path).resolve()
            if not str(target).startswith(str(upload_root) + os.sep) or not target.is_file():
                raise FileNotFoundError(f"Document not found: {relative_path}")

            target.unlink()
            ingest_dataset(str(self.active_dataset_dir), str(self.settings.index_dir))

        return self.get_workspace_status()

    def retrieve_chunks(
        self, query: str, top_k: int = 6, source_filter: str = ""
    ) -> list[dict]:
        store = self._load_store()
        if not store:
            return []

        chunks: list[dict] = store.get("chunks", [])
        bm25 = store.get("bm25")
        if not chunks:
            return []

        chroma_client = chromadb.PersistentClient(path=str(self.settings.index_dir / "chroma"))
        collection = chroma_client.get_collection("investigative_docs")

        flt = source_filter.strip().lower()
        if flt:
            allowed_indices = [
                i
                for i, c in enumerate(chunks)
                if flt in c["metadata"]["source"].lower()
                or flt in c["metadata"]["type"].lower()
            ]
            if not allowed_indices:
                return []
            matching_sources = sorted({chunks[i]["metadata"]["source"] for i in allowed_indices})
            where_clause = (
                {"source": {"$in": matching_sources}}
                if len(matching_sources) > 1
                else {"source": matching_sources[0]}
            )
            n_fetch = min(18, len(allowed_indices))
            vec_res = collection.query(query_texts=[query], n_results=n_fetch, where=where_clause)
        else:
            allowed_indices = list(range(len(chunks)))
            n_fetch = min(18, len(chunks))
            vec_res = collection.query(query_texts=[query], n_results=n_fetch)

        scores: dict[str, float] = {}
        ids_list = vec_res.get("ids", [[]])[0]
        for rank_v, doc_id in enumerate(ids_list):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (60 + rank_v)

        if bm25 is not None:
            bm25_scores = bm25.get_scores(tokenize(query))
            ranked_indices = sorted(
                allowed_indices, key=lambda i: bm25_scores[i], reverse=True
            )[:18]
            for rank_b, idx in enumerate(ranked_indices):
                if bm25_scores[idx] > 0:
                    doc_id = chunks[idx]["id"]
                    scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (60 + rank_b)

        fused_ids = sorted(scores.keys(), key=lambda k: scores[k], reverse=True)[:18]
        id_map = {c["id"]: c for c in chunks}
        candidates = [
            {**id_map[doc_id], "rrf_score": scores[doc_id]}
            for doc_id in fused_ids
            if doc_id in id_map
        ]

        reranked = self._get_verifier().rerank_chunks(query, candidates, top_k=top_k)
        for item in reranked:
            if not item.get("score") and item["id"] in scores:
                item["score"] = round(scores[item["id"]], 4)
        return reranked

    def _resolve_llm_params(
        self, req: ChatRequest
    ) -> tuple[str, str, str]:
        provider = (req.provider or self.settings.default_provider).strip().lower()
        preset_url, preset_model = PROVIDER_DEFAULTS.get(
            provider, (self.settings.default_base_url, self.settings.default_model)
        )
        base_url = (req.base_url or "").strip() or (
            self.settings.default_base_url if provider == self.settings.default_provider else preset_url
        )
        model = (req.model or "").strip() or (
            self.settings.default_model if provider == self.settings.default_provider else preset_model
        )
        api_key = self.settings.resolve_api_key(req.api_key, provider=provider)
        return api_key, base_url, model

    @staticmethod
    def _build_extractive_answer(
        question: str, citations: list[Citation], schema_preview: str
    ) -> str:
        if not citations:
            if schema_preview.strip():
                return (
                    "No unstructured text passages matched your query directly, "
                    "but structured SQL tables are indexed in this workspace.\n\n"
                    "Configure an LLM API key in `.env` or Settings to enable SQL + multi-hop synthesis.\n\n"
                    f"**Indexed Schema Summary Preview:**\n```\n{schema_preview[:1200]}\n```"
                )
            return (
                "No matching passages were found in the currently indexed documents for your query."
            )

        lines = [
            f"Found **{len(citations)}** relevant source passage(s) for: *{question}*",
            "",
            "> **Retrieval-Only Mode**: Add an LLM API key in `.env` or **Settings** to generate full synthesized answers. Below are the top verified excerpts ranked by hybrid vector + BM25 + cross-encoder search:",
            "",
        ]
        for cit in citations:
            snippet = " ".join(cit.excerpt.strip().split())
            if len(snippet) > 340:
                snippet = snippet[:337] + "..."
            lines.append(
                f"- **[{cit.index}] `{cit.filename}` ({cit.locator})**: {snippet}"
            )
        return "\n".join(lines)

    @staticmethod
    def _extract_agent_citations(trace: list[dict], retrieved: list[dict]) -> list[Citation]:
        citations: list[Citation] = []
        seen: set[tuple[str, str]] = set()

        for c in retrieved:
            src = c["metadata"]["source"]
            loc = c["metadata"]["locator"]
            key = (src, loc)
            if key in seen:
                continue
            seen.add(key)
            citations.append(
                Citation(
                    id=c["id"],
                    index=len(citations) + 1,
                    filename=src,
                    locator=loc,
                    source_type=c["metadata"].get("type", "document"),
                    excerpt=c["text"][:800],
                    score=float(c.get("score", 0.0)),
                )
            )

        for step in trace:
            tool = step.get("tool", "")
            output = step.get("output", "")
            if tool == "execute_sql" and not output.startswith("ERROR:"):
                key = ("workspace.db", f"Hop {step['hop']} SQL")
                if key not in seen:
                    seen.add(key)
                    citations.append(
                        Citation(
                            id=f"sql_hop_{step['hop']}",
                            index=len(citations) + 1,
                            filename="workspace.db",
                            locator=f"Hop {step['hop']} SQL",
                            source_type="sqlite",
                            excerpt=output[:800],
                            score=1.0,
                        )
                    )
            elif tool in {"grep_exact", "read_lines"} and output:
                rel = step.get("args", {}).get("relative_path") or step.get("args", {}).get(
                    "filename_contains", "logs"
                )
                key = (str(rel), f"Hop {step['hop']} {tool}")
                if key not in seen:
                    seen.add(key)
                    citations.append(
                        Citation(
                            id=f"log_hop_{step['hop']}",
                            index=len(citations) + 1,
                            filename=str(rel),
                            locator=f"Hop {step['hop']} {tool}",
                            source_type="log",
                            excerpt=output[:800],
                            score=1.0,
                        )
                    )
        return citations

    def answer_question(self, req: ChatRequest) -> ChatResponse:
        started = time.perf_counter()
        status = self.get_workspace_status()

        if not status.indexed:
            if status.stats.total_files > 0:
                status = self.rebuild_index()
            else:
                raise ValueError(
                    "No documents are indexed yet. Upload at least one document or load the sample dataset first."
                )

        if status.stats.chunks_indexed == 0 and status.stats.tables_indexed == 0:
            raise ValueError(
                "No searchable content found in the active workspace. Upload a supported document first."
            )

        api_key, base_url, model = self._resolve_llm_params(req)

        if req.mode == "agent":
            if not api_key:
                raise ValueError(
                    "An LLM API key is required for Multi-Hop Agent mode. Set LLM_API_KEY in .env, enter one in Settings, or switch to Standard RAG mode."
                )
            agent = InvestigativeAgent(
                str(self.active_dataset_dir),
                str(self.settings.index_dir),
                api_key,
                base_url,
                model,
            )
            answer, raw_trace = agent.run(req.question, max_hops=req.max_hops)
            retrieved = self.retrieve_chunks(req.question, top_k=req.top_k, source_filter=req.source_filter)
            citations = self._extract_agent_citations(raw_trace, retrieved)
            trace = [
                TraceStep(
                    hop=item["hop"],
                    tool=item["tool"],
                    args=item.get("args", {}),
                    output=item.get("output", ""),
                )
                for item in raw_trace
            ]
            latency_ms = int((time.perf_counter() - started) * 1000)
            return ChatResponse(
                answer=answer,
                mode="agent",
                used_llm=True,
                model=model,
                citations=citations,
                warnings=agent.last_audit_warnings,
                trace=trace,
                latency_ms=latency_ms,
            )

        # Standard RAG mode
        retrieved = self.retrieve_chunks(
            req.question, top_k=req.top_k, source_filter=req.source_filter
        )
        citations = [
            Citation(
                id=c["id"],
                index=idx,
                filename=c["metadata"]["source"],
                locator=c["metadata"]["locator"],
                source_type=c["metadata"].get("type", "document"),
                excerpt=c["text"],
                score=round(float(c.get("score", 0.0)), 4),
            )
            for idx, c in enumerate(retrieved, start=1)
        ]

        schema_path = self.settings.index_dir / "schema_summary.txt"
        schema_text = schema_path.read_text(encoding="utf-8") if schema_path.exists() else ""

        if not api_key:
            answer = self._build_extractive_answer(req.question, citations, schema_text)
            latency_ms = int((time.perf_counter() - started) * 1000)
            return ChatResponse(
                answer=answer,
                mode="standard",
                used_llm=False,
                model="retrieval-only",
                citations=citations,
                warnings=[],
                trace=[],
                latency_ms=latency_ms,
            )

        context_blocks = [
            f"[{c.index}] --- SOURCE: {c.filename} ({c.locator}) ---\n{c.excerpt}"
            for c in citations
        ]
        if schema_text.strip() and not citations:
            context_blocks.append(f"[Schema Summary]\n{schema_text[:6000]}")

        context_str = "\n\n".join(context_blocks) if context_blocks else "No matching excerpts found."
        evidence_corpus = "\n\n".join(
            f"--- SOURCE: {c.filename} ({c.locator}) ---\n{c.excerpt}" for c in citations
        )

        messages: list[dict[str, str]] = [
            {"role": "system", "content": STANDARD_RAG_PROMPT},
        ]
        for turn in req.history[-6:]:
            messages.append({"role": turn.role, "content": turn.content})
        messages.append(
            {
                "role": "user",
                "content": (
                    f"Retrieved Document Context:\n{context_str}\n\n"
                    f"Question: {req.question}"
                ),
            }
        )

        client = OpenAI(api_key=api_key, base_url=base_url)
        resp = client.chat.completions.create(
            model=model,
            messages=messages,  # type: ignore[arg-type]
            temperature=0.0,
        )
        answer = resp.choices[0].message.content or "No answer generated."
        warnings = HybridRerankerAndVerifier.audit_citations(answer, evidence_corpus)
        latency_ms = int((time.perf_counter() - started) * 1000)
        return ChatResponse(
            answer=answer,
            mode="standard",
            used_llm=True,
            model=model,
            citations=citations,
            warnings=warnings,
            trace=[],
            latency_ms=latency_ms,
        )
