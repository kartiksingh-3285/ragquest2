# RAGQuest

A multi-source Retrieval-Augmented Generation (RAG) web application for uploading documents, building hybrid vector + lexical indexes, and asking grounded questions with verifiable source citations.

## Features

- **Multi-Format Document Ingestion**: Supports PDF (with layout-aware text and Markdown table extraction), DOCX, Markdown, TXT, CSV, TSV, Excel (`.xlsx`/`.xls`), JSON, JSONL, YAML, `.log`, and SQLite databases.
- **Hybrid Retrieval + Cross-Encoder Reranking**: Combines dense semantic search (`ChromaDB` with local `all-MiniLM-L6-v2` ONNX embeddings) and sparse lexical search (`BM25Okapi`) using Reciprocal Rank Fusion (RRF), followed by CPU cross-encoder reranking (`FlashRank` `ms-marco-MiniLM-L-12-v2`).
- **Two Question-Answering Modes**:
  - **Standard RAG**: Fast hybrid retrieval + grounded LLM synthesis with inline `[1]` source citations (or retrieval-only extractive mode when no LLM key is configured).
  - **Multi-Hop Agent**: ReAct investigative agent (`agent.py`) capable of executing read-only SQLite queries, hybrid search, exact regex log grepping, and line-level inspection with deterministic post-generation citation auditing (`verifier.py`).
- **Interactive Web Dashboard**:
  - Drag-and-drop multi-file upload with size/type validation and automatic re-indexing.
  - Document management sidebar with search filtering, index metrics, and safe deletion confirmation.
  - Chat workspace with starter prompts, loading skeletons, error recovery, dark/light theme support, and expandable citation cards showing exact file locators and excerpts.
- **Standalone Forensic Console**: Includes a Streamlit UI (`app.py`) for local multi-source dataset inspection and regression preset execution.

## Architecture

```text
+---------------------------+        HTTP / JSON         +----------------------------------+
|   React + Vite Frontend   | <------------------------> |         FastAPI Backend          |
|  (frontend/src/App.tsx)   |                            |   (backend/main.py, service.py)  |
+---------------------------+                            +----------------+-----------------+
                                                                          |
                       +--------------------------------------------------+--------------------------------------------------+
                       v                                                  v                                                  v
         +---------------------------+                      +---------------------------+                      +---------------------------+
         |   Ingestion Engine        |                      |   Hybrid Retriever        |                      |   Multi-Hop Agent & Audit |
         |   (ingest.py)             |                      |   (ChromaDB + BM25Okapi)  |                      |   (agent.py, verifier.py) |
         +-------------+-------------+                      +-------------+-------------+                      +---------------------------+
                       |                                                  |
                       v                                                  v
         +---------------------------+                      +---------------------------+
         |  rag_storage/workspace.db |                      |  rag_storage/chroma + pkl |
         +---------------------------+                      +---------------------------+
```

### Project Layout

```text
.
├── backend/
│   ├── config.py             # Environment configuration and provider defaults
│   ├── main.py               # FastAPI endpoints and static SPA serving
│   ├── schemas.py            # Pydantic request/response contracts
│   └── service.py            # Document management, retrieval, and Q&A service
├── frontend/
│   ├── index.html
│   ├── package.json
│   └── src/
│       ├── api/client.ts     # Typed HTTP client
│       ├── components/       # Header, DocumentSidebar, ChatWorkspace, CitationPanel, SettingsDialog
│       ├── styles/           # Design tokens (light/dark) and responsive layout CSS
│       └── test/             # Vitest + React Testing Library suite
├── tests/
│   ├── regression_suite.py   # Multi-source loophole acceptance & regression suite
│   └── test_api_and_rag.py   # FastAPI upload, retrieval, citation, and error handling tests
├── ingest.py                 # Document parser, chunker, SQLite loader, and index builder
├── verifier.py               # FlashRank reranker and deterministic citation auditor
├── agent.py                  # Multi-hop ReAct tool-calling agent
├── app.py                    # Streamlit investigation console
├── .env.example              # Environment variable template
└── requirements.txt          # Python dependencies
```

## Prerequisites

- **Python** 3.11+
- **Node.js** 20+ and **npm**

## Installation & Setup

### 1. Clone and configure environment variables

```bash
git clone https://github.com/kartiksingh-3285/ragquest2.git
cd ragquest2
cp .env.example .env
```

Edit `.env` and add an API key for any OpenAI-compatible provider (`LLM_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY`).

> Without an API key, Standard RAG mode automatically runs in **Retrieval-Only Mode**, ranking and citing relevant document excerpts locally without calling an external LLM.

### 2. Install Python dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Install Frontend dependencies

```bash
cd frontend
npm install
cd ..
```

## Running the Application

### Development Mode (FastAPI + Vite Hot Reload)

Start the backend API server in one terminal:

```bash
uvicorn backend.main:app --reload --port 8000
```

Start the frontend development server in another terminal:

```bash
cd frontend
npm run dev
```

Open `http://localhost:5173` in your browser. Vite proxies `/api/*` requests to `http://127.0.0.1:8000`.

### Production Build (Single-Server Mode)

Build the frontend bundle and serve both API and static assets from FastAPI:

```bash
cd frontend
npm run build
cd ..
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

### Streamlit Console (Optional)

```bash
streamlit run app.py
```

## API Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Service health check |
| `GET` | `/api/workspace` | Active dataset status, index counts, and provider defaults |
| `POST` | `/api/workspace/switch` | Switch between `uploads` and `sample` dataset (if present) |
| `POST` | `/api/index/rebuild` | Rebuild SQLite, ChromaDB, and BM25 indexes |
| `GET` | `/api/documents` | List indexed documents and chunk counts |
| `POST` | `/api/documents/upload` | Upload one or more documents and rebuild the index |
| `DELETE` | `/api/documents/{path}` | Delete an uploaded document and re-index |
| `POST` | `/api/chat` | Ask a question in `standard` or `agent` mode with citations |

## Testing & Verification

### Backend Unit & API Tests

```bash
pytest tests/test_api_and_rag.py -v
```

### Frontend Tests & Type-Checked Production Build

```bash
cd frontend
npm test
npm run build
```

### Multi-Source Regression Suite (requires local `mwi_dataset-main` directory)

```bash
python3 -m tests.regression_suite
```

## Security Notes

- Never commit `.env` or API keys to version control.
- Uploaded filenames are sanitized and constrained within the configured `RAG_UPLOAD_DIR`.
- SQL queries executed by the agent run against SQLite in read-only URI mode (`?mode=ro`) with write/DDL statements blocked.
