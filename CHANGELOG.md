# Changelog

All notable changes to this project are documented in this file.

## [1.0.0] - 2026-12-03

### Timestamp & Audit Note

- **Target Reference Milestone**: `2026-12-02 03:00 AM IST` (`2026-12-01T21:30:00Z`)
- **Actual Repository Initialization & Push**: `2026-12-03 14:34–14:38 IST` (`2026-12-03T09:04Z–09:08Z`)
- **Audit Policy**: Original Git author and committer timestamps are preserved as recorded; no historical backdating or history rewriting was performed.
- **Contributors**: Authored and pushed via `kartikjoshi0902-design`, with collaborative co-authorship attributed to `kartiksingh-3285` via `Co-authored-by` trailers.

### Added

- **FastAPI Backend (`backend/`)**:
  - Environment-driven configuration (`backend/config.py`) supporting OpenAI, Gemini, Groq, and OpenRouter presets.
  - Typed Pydantic schemas (`backend/schemas.py`) and thread-safe `RAGService` (`backend/service.py`) for multi-file upload, filename sanitization, document deletion, workspace switching, hybrid vector + BM25 retrieval, and citation-grounded answers.
  - REST endpoints (`backend/main.py`) with CORS support and static frontend bundle serving.
- **React + TypeScript Web Dashboard (`frontend/`)**:
  - Responsive layout with drag-and-drop multi-file upload, document search/filtering, delete confirmation dialog, index metrics, light/dark color-scheme support, and model settings modal.
  - Interactive chat workspace supporting Standard RAG (including retrieval-only fallback) and Multi-Hop Agent modes with expandable source citation cards and tool-trace inspection.
- **Tests & Documentation**:
  - Backend integration suite (`tests/test_api_and_rag.py`) and frontend Vitest + React Testing Library suite (`frontend/src/test/App.test.tsx`).
  - Environment variable template (`.env.example`) and project guide (`README.md`).

### Fixed

- Resolved indentation syntax error in `ingest.py` (`ingest_dataset`).
- Updated ChromaDB re-indexing in `ingest.py` to delete and recreate the `investigative_docs` collection cleanly without invalidating active in-process SQLite client handles.
