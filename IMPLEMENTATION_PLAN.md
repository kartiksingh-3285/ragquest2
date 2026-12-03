# Implementation Plan: Universal Multi-Source Forensic RAG Investigator

## 1. Problem Scope & Design Constraints
- **Objective**: Build a plug-and-play, data-agnostic Multi-Source RAG Investigative Chatbot capable of answering 7+ hop enterprise audit, compliance, and security incident questions across structured databases, policy documents, emails/attachments, Slack exports, and multi-megabyte system/audit logs—backed by exact verifiable citations.
- **Round 1 → Round 2 Constraint**: Code freezes at **2:00 PM (Dec 3, 2026)** on `mwi_dataset-main`, and the frozen codebase must run on an **unseen dataset** in Round 2 (**Dec 4, 2026 at 10:00 AM**). Consequently, **zero table names, file paths, or domain entities are hardcoded** in the ingestion, retrieval, verification, or agent layers.

---

## 2. Project File Architecture

| File | Responsibility |
| :--- | :--- |
| `ingest.py` | Universal dataset scanner, SQLite/CSV/TSV/Excel unification, layout-aware PDF/DOCX/TXT/JSON/JSONL chunker, Slack & attachment enrichment, ChromaDB + BM25 index builder, and compact schema generator. |
| `verifier.py` | Local CPU cross-encoder reranker (`FlashRank`) and deterministic post-generation citation auditor (`audit_citations`). |
| `agent.py` | Multi-hop ReAct tool-calling agent (`InvestigativeAgent`) with 6 tools, context compaction, rate-limit retries, and 1-pass citation self-correction. |
| `app.py` | Streamlit investigation console with dataset path hot-swap, provider selector, regression prompt presets, session-persistent report rendering, Markdown download, and tool-trace inspector. |
| `tests/regression_suite.py` | Automated offline acceptance suite for all engineering loopholes plus the 6 mandatory regression test prompts (`--live` mode supported). |
| `requirements.txt` | Pinned CPU-friendly Python dependencies. |
| `.gitignore` | Excludes `rag_storage/`, `mwi_dataset-main/`, `.env`, and `__pycache__/`. |

---

## 3. Models, Libraries & Runtime Stack

| Component | Technology / Model | Configuration & Purpose |
| :--- | :--- | :--- |
| **Dense Vector Store & Embeddings** | `chromadb>=0.5.0` (`ONNXMiniLM_L6_V2` / `all-MiniLM-L6-v2`) | Local ONNX embedding model cached in `~/.cache/chroma/onnx_models/` (no GPU/PyTorch required). |
| **Sparse Lexical Retrieval** | `rank-bm25>=0.2.2` (`BM25Okapi`) | Custom regex tokenizer `r"[a-zA-Z0-9_\-./:@]+"` preserving exact IDs (`PAY-8801`, `CR-208`), S3 URIs, IPs, and emails. |
| **CPU Cross-Encoder Reranker** | `flashrank>=0.2.9` (`ms-marco-MiniLM-L-12-v2`) | Cached outside OneDrive in `~/.cache/flashrank`; reranks top-18 fused RRF candidates to top-6 on CPU with graceful fallback to RRF order. |
| **Structured Data Engine** | Python `sqlite3` + `pandas` + `openpyxl` + `tabulate` | Read-only `?mode=ro` SQLite execution merging `.db`/`.sqlite`, `.csv`, `.tsv`, and `.xlsx`/`.xls` into `rag_storage/workspace.db`. |
| **Document Parsers** | `pymupdf>=1.24.0` (`pymupdf`), `python-docx>=1.1.0` | Page-level PDF text (`sort=True`) + `find_tables()` Markdown table extraction; DOCX paragraphs & tables. |
| **LLM Reasoning Client** | `openai>=1.50.0` (`temperature=0.0`) | OpenAI-compatible tool-calling client supporting Google Gemini (`gemini-2.5-pro`), OpenAI (`gpt-4o`), Groq (`llama-3.3-70b-versatile`), and OpenRouter. |
| **Frontend Console** | `streamlit>=1.38.0` + `python-dotenv>=1.0.0` | Interactive UI with Round 2 directory hot-swap and Markdown export. |

---

## 4. End-to-End 4-Layer Technical Design

```text
[Any Dataset Directory]
   │
   ├─► (.db/.sqlite, .csv, .tsv, .xlsx/.xls) ──► workspace.db (RO) + schema_summary.txt (<=12 KB)
   ├─► (.pdf, .docx, .md, .txt)              ──► Page/Table/Line-Tagged Chunks + Parent Email Links
   ├─► (.json, .jsonl <= 5,000 records)      ──► Enriched Record Chunks (Slack Users/Channels Resolved)
   └─► (.log, large .jsonl/.json, .csv, etc.)──► Raw Line-Indexed Registry (grep_exact + read_lines)
          │
          ▼
[Hybrid Storage: ChromaDB (Dense) + BM25Okapi (Sparse)] ──► RRF (k=60) ──► FlashRank Reranker (Top-18 → Top-6)
          │
          ▼
[Multi-Hop ReAct Agent (4–15 Hops, 6 Tools, Context Compaction > 48 KB)]
          │
          ▼
[Deterministic Python Citation Audit] ──► (1 Self-Correction Pass if unverified locators) ──► [3-Section Report]
```

### Layer 1: Universal Multi-Source Ingestion (`ingest.py`)
1. **Clean Index Rebuild**: `ingest_dataset(dataset_dir, index_dir)` deletes only dataset-specific artifacts (`workspace.db`, `schema_summary.txt`, `bm25_store.pkl`, `chroma/`) so cached model weights remain intact offline.
2. **Unified SQLite Workspace (`workspace.db`)**:
   - Imports every table from all `*.db` / `*.sqlite` files with case-insensitive collision-safe `_safe_table_name()` and source-file annotations (`[source: <rel_path>]`).
   - Loads `*.csv` as `csv_<stem>`, `*.tsv` as `tsv_<stem>`, `*.xlsx`/`*.xls` sheets as `xls_<stem>_<sheet>`, and structured `.json`/`.jsonl` logs/arrays (`<= 100,000` records) as `json_<stem>` tables with an explicit `line_number` column (e.g., `json_cloud_acl_audit` with 8,000 rows) using `encoding="utf-8", encoding_errors="replace"`.
3. **Bounded Runtime Schema (`schema_summary.txt`)**:
   - Generates `CREATE TABLE` DDL + row counts + `[source: ...]` tag + up to 2 sample rows (55-char cell truncation) when `<= 15` tables.
   - Switches to compact column lists (`PRAGMA table_info`) above 8,200 chars and enforces a hard **12,000-character** ceiling.
4. **Layout-Aware PDF Extraction (`_extract_pdf_page_content`)**:
   - Uses `page.get_text("text", sort=True)` plus `page.find_tables()` (converted via `.to_markdown()`) to preserve multi-column shift schedules and policy threshold matrices.
   - Prepends a **300-character `[Context from Page N-1 — cite Page N-1 if using this snippet]: ... [Start of Page N]`** header across adjacent pages so rules split across page boundaries retain their true origin page citation.
   - Flags pages with `< 30` extractable characters as scanned/image-only and attempts optional `pytesseract` OCR if Tesseract is installed.
5. **Entity & Attachment Enrichment**:
   - `_resolve_slack_maps()` indexes `*users*.json` and `*channels*.json` (supporting both `user_id`/`channel_id` and `id`), injecting `resolved_user` and `resolved_channel` fields into JSON/JSONL records.
   - `_build_attachment_parent_map()` parses `*email*.json` `attachments` fields and prepends `[Parent Email: <id> | From: <sender> | To: <recipients> | Date: <ts> | Subject: <subject>]` onto matching `.txt`/`.md` attachment chunks.
6. **Large JSON & JSONL Handling**:
   - Structured `.json` files (arrays, dict-of-lists, dict-of-dicts, single objects) are parsed regardless of byte size (`> 450 KB` supported) and indexed when `<= 5,000` records.
   - `.jsonl` files (or newline-delimited `.json` fallback) are indexed line-by-line up to 3,000 lines; multi-megabyte raw audit logs (e.g., 8,000-line `cloud_acl_audit.json`) bypass vector embedding and stay in `raw_searchable_files` to avoid semantic noise and preserve exact 1-indexed line numbers.
7. **Chunk Sizing & Error Transparency**:
   - `add_chunk()` enforces a 1,900-char stride / 2,200-char cap so ONNX token limits are never exceeded.
   - Unsupported extensions and parse failures are explicitly returned in `unsupported_files` and `failed_files`.

### Layer 2: Hybrid Retrieval & Reranking (`agent.py` & `verifier.py`)
1. **Reciprocal Rank Fusion (RRF)**: `_tool_hybrid_search(query, top_k=6, source_filter="")` fetches up to 18 dense ChromaDB hits and top-18 BM25 hits, scoring each chunk as $\sum \frac{1}{60 + \text{rank}}$.
2. **Pre-Filtered Source Filtering**: When `source_filter` (`"pdf"`, `"docx"`, `"emails"`, `"slack"`, `"attachments"`, etc.) is set, both BM25 and ChromaDB (`where={"source": {"$in": matching_sources}}`) are pre-filtered before ranking so high-volume formats never starve low-volume formats like `.docx`.
3. **CPU Cross-Encoder Reranking & Offline Guard**: `HybridRerankerAndVerifier.rerank_chunks()` sets `HF_HUB_OFFLINE=1` when `~/.cache/flashrank/ms-marco-MiniLM-L-12-v2` is already cached (and `ANONYMIZED_TELEMETRY=False` for ChromaDB) to avoid offline stalls, reranking top-18 candidates to `top_k` with graceful RRF fallback.

### Layer 3: Multi-Hop ReAct Investigation Engine (`agent.py`)
1. **Six Data-Agnostic Tools**:
   - `list_dataset_files()`: Lists all files in the active dataset folder.
   - `describe_table(table_name)`: Returns live `CREATE TABLE` DDL, row count, and 5 sample rows for any table.
   - `execute_sql(query)`: Strips leading `--` / `/* */` SQL comments, rejects write/DDL statements, and executes read-only `SELECT` / `WITH` / `PRAGMA` queries against `file:workspace.db?mode=ro` (capped at 100 rows).
   - `hybrid_search(query, top_k=6, source_filter="")`: Pre-filtered RRF + FlashRank search across indexed documents and communications.
   - `grep_exact(pattern, filename_contains="")`: Regex/literal scan across all `raw_files`, returning a `MATCH SUMMARY` (total match counts + compressed line ranges per file) and context windows (`max_per_file=3`, `max_total_windows=18`). Pretty-printed multi-line `.json` hits expand to balanced `{ ... }` object boundaries (up to `±25` lines), while lines `> 600` chars slice `±500` chars around the regex match offset and expand to enclosing `{...}` JSON braces.
   - `read_lines(relative_path, start_line, end_line, char_offset=0, char_limit=4000)`: Reads up to 150 exact 1-indexed lines with optional character-offset slicing for minified JSON.
2. **Resilience & Context Management**:
   - Default `max_hops = 14` (UI slider `4–20`), with parallel tool-call batching encouraged in `SYSTEM_PROMPT`.
   - `_call_llm()` retries up to 4 times with exponential backoff (`1s, 2s, 4s`) on `429`, rate-limit, timeout, and `5xx` errors.
   - Malformed tool-call JSON arguments are caught and returned to the model as a recoverable observation.
   - `_compact_old_tool_messages()` compacts `role: "tool"` messages older than the most recent 6 tool calls when total conversation characters exceed `48,000`, explicitly preserving headers and lines containing IDs/locators (`PAY-`, `CR-`, `EMP-`, `L\d+:`, `Page`, `SOURCE:`, `MATCH SUMMARY:`), while retaining full untruncated `obs_clipped` (`15,000` chars/call) in `raw_outputs_for_audit`.
3. **System Prompt Protocol**:
   - Enforces SQLite-only syntax (`COLLATE NOCASE`, `TRIM()`, `CAST(REPLACE(col, ',', '') AS REAL)`, broad `LIKE 'YYYY-MM-DD%'` for timezone skew, CTE pre-aggregation to avoid Cartesian joins).
   - Requires checking later Town Hall minutes, checklists, changelogs, emails, and Slack for policy version drift and formal overrides before concluding any violation.
   - Enforces confidence classification (`CONFIRMED`, `STRONGLY SUPPORTED`, `INFERRED`, `UNRESOLVED`, `NOT FOUND`), explicit `"NO RECORD FOUND across [sources checked]"` reporting on missing records, mandatory citation tags (`[SQL: table:pk]`, `[DOC: file#pN]`, `[LOG: file:line]`, `[EMAIL: EM-xxxx]`, `[SLACK: SL-xxxx]`), and the fixed 3-section report structure (`## 1. Executive Finding`, `## 2. Cross-Source Investigative Trace`, `## 3. Supporting Evidence`).

### Layer 4: Deterministic Citation Gate & UI (`verifier.py` & `app.py`)
1. **Citation Audit (`audit_citations`)**:
   - Verifies line numbers (`line N`, `LN`, `[LOG: file:N]`, and compressed grep ranges) using strict word-boundary regex (`(?:\bline\s+{ln}\b|\bL{ln}:|\b{ln}:)`) so `line 71` cannot falsely match `line 7108`.
   - Verifies **paired `(filename, locator)` co-occurrence** within the same evidence block for `[DOC: file#pN]` and `[LOG: file:line]` so locators cannot be swapped across files.
   - Verifies PDF page citations (`Page N`, `#pN`), alphanumeric IDs (`\b[A-Z]{2,5}-\d{2,6}(?:-\d{2,6})?\b`), and multi-digit numeric figures (`>= 4` digits) in `## 3. Supporting Evidence` against the full untruncated session tool outputs.
   - Triggers one automatic LLM correction pass if any unverified locator is detected, and surfaces any residual warnings in `agent.last_audit_warnings` (`st.warning()` in `app.py`).
2. **Streamlit Investigation Console (`app.py`)**:
   - Sidebar controls for Dataset Directory Path, Index Storage Path, one-click index rebuild (displaying `unsupported_files` / `failed_files`), LLM provider presets, and `max_hops` slider (`4–20`, default `14`).
   - Built-in dropdown to load any of the 6 Mandatory Regression Test Prompts (`REGRESSION_PROMPTS`).
   - Persists `last_answer` and `last_trace` in `st.session_state`, provides `.md` file download, raw Markdown copy block, and expandable per-hop tool call trace.

---

## 5. Verification Matrix (18 Loopholes)

| # | Loophole | Implemented Mechanism | Verification Status |
| :-: | :--- | :--- | :--- |
| 1 | Alphabetical `grep_exact` starvation | Per-file cap (`max_per_file=3`) + `MATCH SUMMARY` | **Verified** (`tests/regression_suite.py`) |
| 2 | Minified / single-line JSON overflow | Match-offset `±500`-char / JSON-brace slicing + `read_lines(char_offset)` | **Verified** (char offset >5,000 test) |
| 3 | 400 KB JSON indexing cliff | JSON array/dict parsing up to 5,000 records regardless of byte size | **Verified** (`>450 KB` `emails_big.json` test) |
| 4 | Cross-page PDF clause splitting | 300-char `[Overlap from Page N-1]` across pages | **Verified** (`MWI_Creator_Monetization_Policy_v4.pdf`) |
| 5 | Multi-column & scanned PDF blindness | `sort=True` + `find_tables()` Markdown + `<30`-char OCR/flag | **Verified** (`Moderation_Team_Shift_Schedule_Nov2026.pdf`) |
| 6 | Unsupported Round 2 extensions | `.xlsx`/`.xls`, `.tsv`, `.jsonl` + `unsupported_files` reporting | **Verified** (synthetic multi-format test) |
| 7 | Timestamp & timezone skew | Broad date `LIKE` + `datetime(..., 'unixepoch')` + UTC prompt rules | Prompt & SQL verified |
| 8 | Formatted numbers & case mismatch | `COLLATE NOCASE`, `TRIM()`, `CAST(REPLACE(..., ',', '') AS REAL)` | **Verified** (`cr-208` / `4,20,000` SQL test) |
| 9 | Cartesian join row multiplication | CTE / separate aggregation queries enforced in `SYSTEM_PROMPT` | **Verified** (non-Cartesian `CR-512` SQL test) |
| 10 | DDL prompt bloat on large schemas | `schema_summary.txt` capped `<= 12,000` chars + `describe_table` | **Verified** (`8,849` chars on `mwi_dataset-main`) |
| 11 | Policy version drift | `SYSTEM_PROMPT` checks Town Hall minutes, checklists, changelogs, Slack/Email | Enforced in prompt + `hybrid_search` |
| 12 | Unresolved entity aliases | `_resolve_slack_maps` (`user_id`/`id`) + alias-expansion prompt rules | Enforced in ingestion & prompt |
| 13 | Orphaned email attachments | `_build_attachment_parent_map` prepends `[Parent Email: ...]` to chunks | **Verified** (`hdfc_fraud_alert_nov17.txt`) |
| 14 | Exhaustive query top-k cutoff | SQLite enumeration via `execute_sql` (up to 100 rows) | Enforced in `execute_sql` & prompt |
| 15 | Context dilution (lost-in-the-middle) | `_compact_old_tool_messages()` > 48 KB + full `raw_outputs_for_audit` | Implemented in `agent.py` |
| 16 | Premature loop stopping | Mandatory check of `role_permissions`, emails, Slack, incidents, overrides | Enforced in `SYSTEM_PROMPT` |
| 17 | Substring line collision & claim drift | Strict word-boundary regex + `[LOG: file:line]` check + full corpus audit | **Verified** (`line 71` vs `line 7108` test) |
| 18 | False synthesis on missing content | Explicit `"NO RECORD FOUND across [sources checked]"` rule + `TEST 6` | Enforced in `SYSTEM_PROMPT` + `TEST 6` |

---

## 6. Execution & Pre-Freeze Runbook

1. **Offline Loophole & Ingestion Verification** (verified passing on `mwi_dataset-main`: 13 SQL tables, 1,261 chunks, 18 raw log files, 44 total files, 0 unsupported/failed):
   ```powershell
   python -m tests.regression_suite
   ```
2. **Live End-to-End Regression (Tests 1–6)**:
   ```powershell
   $env:LLM_API_KEY="your-api-key"
   python -m tests.regression_suite --live
   ```
3. **Launch Investigation UI (Round 1 & Round 2 Hot-Swap)**:
   ```powershell
   streamlit run app.py
   ```
   - For Round 2, enter the unseen dataset folder path in the sidebar and click **Build / Rebuild Multi-Source Index**—no code changes required.
