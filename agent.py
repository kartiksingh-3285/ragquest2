import os
import re
import time
import json
import pickle
import sqlite3
from pathlib import Path
import pandas as pd

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
import chromadb
from openai import OpenAI
from ingest import tokenize
from verifier import HybridRerankerAndVerifier


SYSTEM_PROMPT = """You are an elite Enterprise Forensic Investigator, Financial Compliance Auditor, Security Analyst, and Multi-Source RAG Agent.
You answer complex investigative questions by correlating SQLite/CSV/TSV/Excel/JSON tables, PDF/DOCX policies, Markdown/TXT docs, emails & attachments, Slack logs, and raw audit/system logs.

CORE INTEGRITY & ANTI-LOOPHOLE RULES:
1. NEVER invent a record, person, approval, rule, email, Slack message, page number, numeric figure, or physical line number. If an expected link does not exist after alias expansion, explicitly state: "NO RECORD FOUND across [sources checked]".
2. SQLITE EXECUTION (`execute_sql` & `describe_table`):
   - Structured JSON arrays/JSONL logs (e.g., `json_<name>`) are also loaded into SQLite with a `line_number` column—use `execute_sql` for `COUNT`/`GROUP BY`/exhaustive enumeration over them, and never use vector search for exact aggregations. Note that `line_number` in `json_*` tables marks the opening line/record index of the JSON object whose full block is shown by `grep_exact`, so do not treat the object's opening line and a nested field match inside it as two separate events.
   - Use SQLite syntax ONLY (`LIKE`, `LIMIT`, `PRAGMA table_info("table")`, `COLLATE NOCASE`, `TRIM()`, `CAST(REPLACE(col, ',', '') AS REAL)`).
   - Avoid Cartesian join row multiplication across two one-to-many tables: aggregate in CTEs/subqueries first or run separate queries.
   - For cross-source timestamps (UTC ISO-8601, IST, Unix epoch), inspect format first, use `datetime(ts, 'unixepoch')` (or `/1000.0` for ms) and broad date `LIKE 'YYYY-MM-DD%'` filters before exact UTC normalization.
3. POLICY & VERSION DRIFT (`hybrid_search`):
   - Check governing policy PDFs/DOCX and ALWAYS check later Town Hall minutes, release checklists, changelogs, emails, and Slack messages for amendments, clarifications, or formal exceptions before concluding.
   - Use `source_filter` (`"pdf"`, `"docx"`, `"emails"`, `"slack"`) if one source type crowds out another.
   - Respect explicit `[Context from Page N-1 — cite Page N-1 if using this snippet]` markers so facts from overlap snippets are cited to their true origin page.
4. ALIAS & ATTACHMENT RESOLUTION:
   - Resolve employee/creator/actor aliases (ID, full name, email, handle, Slack user ID, workstation IP) before searching other sources.
   - When an email attachment matches, also trace its parent email in emails JSON.
5. LOGS & LINE NUMBERS (`grep_exact` & `read_lines`):
   - Search across all relevant logs (do not stop on the first alphabetical file).
   - Use `read_lines` (with `char_offset` for minified single-line JSON) to inspect full context and verify exact 1-indexed physical line numbers.
6. EFFICIENCY & NEVER STOP PREMATURELY:
   - Batch independent tool calls in parallel in the same turn (e.g., query SQLite and search policy PDFs together) to preserve hops for deep cross-referencing.
   - Before declaring any action unauthorized or a policy violation, check `role_permissions`, emails, Slack, incidents, and override records.
7. CONFIDENCE LABELS:
   - Distinguish `CONFIRMED`, `STRONGLY SUPPORTED`, `INFERRED`, `UNRESOLVED`, and `NOT FOUND`.

MANDATORY CITATION FORMATS:
- SQLite / Tabular: `[SQL: table_name:primary_key]`
- PDF / Docs: `[DOC: filename#pN]` (or `Page N`)
- Logs / JSONL / Raw files: `[LOG: filename:line_number]` (or `line N`)
- Emails: `[EMAIL: EM-xxxx]`
- Slack: `[SLACK: SL-xxxx]`

MANDATORY FINAL OUTPUT FORMAT (EXACTLY THREE SECTIONS):
## 1. Executive Finding
(Direct answer: what happened, who was involved, authorization/violation status, approvals/overrides, impact, confidence level, and any unresolved gaps, with inline citations.)

## 2. Cross-Source Investigative Trace
(Numbered chronological or logical chain showing each hop, discovered fact, source, ID, timestamp, and corroboration across sources.)

## 3. Supporting Evidence
| Source Type | File / Table Name | Exact Locator (Row ID / Page / Line / Message ID) | Verbatim / Verified Fact |
| :--- | :--- | :--- | :--- |
(Include every citation used above. Never cite a locator or number that did not appear verbatim in tool outputs.)
"""


def _compress_line_ranges(line_nums: list[int]) -> str:
    if not line_nums:
        return ""
    ranges = []
    start = prev = line_nums[0]
    for n in line_nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = n
    ranges.append(str(start) if start == prev else f"{start}-{prev}")
    if len(ranges) > 15:
        return ", ".join(ranges[:12]) + f", ... (+{len(ranges) - 12} more ranges, last={ranges[-1]})"
    return ", ".join(ranges)


def _strip_leading_sql_comments(sql: str) -> str:
    s = sql.strip()
    while True:
        if s.startswith("--"):
            nl = s.find("\n")
            s = s[nl + 1 :].lstrip() if nl != -1 else ""
        elif s.startswith("/*"):
            end = s.find("*/")
            s = s[end + 2 :].lstrip() if end != -1 else ""
        else:
            break
    return s


class InvestigativeAgent:
    def __init__(self, dataset_dir: str, index_dir: str, api_key: str, base_url: str, model: str):
        self.dataset_path = Path(dataset_dir).resolve()
        self.index_path = Path(index_dir).resolve()
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model
        self.verifier = HybridRerankerAndVerifier()
        self.last_audit_warnings: list[str] = []

        self.schema_summary = (self.index_path / "schema_summary.txt").read_text(encoding="utf-8")
        chroma_client = chromadb.PersistentClient(path=str(self.index_path / "chroma"))
        self.collection = chroma_client.get_collection("investigative_docs")

        with open(self.index_path / "bm25_store.pkl", "rb") as f:
            store = pickle.load(f)
        self.bm25 = store["bm25"]
        self.chunks = store["chunks"]
        self.raw_files = store["raw_files"]
        self.all_files = store.get("all_files", self.raw_files)

    def _call_llm(self, **kwargs):
        last_err = None
        for attempt in range(4):
            try:
                return self.client.chat.completions.create(**kwargs)
            except Exception as exc:
                last_err = exc
                msg = str(exc).lower()
                transient = any(tok in msg for tok in ("429", "rate", "timeout", "503", "502", "500", "overloaded"))
                if not transient or attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        raise last_err

    def _tool_list_files(self) -> str:
        return "\n".join(self.all_files) if self.all_files else "No files indexed."

    def _tool_describe_table(self, table_name: str) -> str:
        clean_name = re.sub(r"[^a-zA-Z0-9_]", "", table_name)
        conn = None
        try:
            db_uri = f"file:{self.index_path / 'workspace.db'}?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True)
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name = ?;", (clean_name,)
            ).fetchone()
            if not row:
                return f"Table '{clean_name}' not found."
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{clean_name}"').fetchone()[0]
            sample_df = pd.read_sql_query(f'SELECT * FROM "{clean_name}" LIMIT 5', conn)
            sample_md = sample_df.to_markdown(index=False) if not sample_df.empty else "(0 rows)"
            return f"Table: {clean_name} ({cnt} rows)\n{row[0]}\nSample rows:\n{sample_md}"
        except Exception as e:
            return f"describe_table error: {e}"
        finally:
            if conn is not None:
                conn.close()

    def _tool_execute_sql(self, query: str) -> str:
        stripped = _strip_leading_sql_comments(query)
        if not re.match(r"^(SELECT|WITH|PRAGMA)\b", stripped, re.IGNORECASE):
            return "ERROR: Only read-only SELECT/WITH/PRAGMA queries are allowed."
        if re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|ATTACH|DETACH|CREATE)\b|\bREPLACE\s+INTO\b", stripped, re.IGNORECASE):
            return "ERROR: Write/DDL statements are forbidden in read-only mode."
        conn = None
        try:
            db_uri = f"file:{self.index_path / 'workspace.db'}?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True)
            cur = conn.cursor()
            cur.execute(stripped)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(100)
            if not rows:
                return "Query returned 0 rows."
            header = " | ".join(cols)
            body = "\n".join(" | ".join(str(v) for v in r) for r in rows)
            trunc = "\n...(truncated at 100 rows)" if len(rows) == 100 else ""
            return f"Columns: {header}\nRows ({len(rows)} shown):\n{body}{trunc}"
        except Exception as e:
            return f"SQL Error (remember SQLite syntax only): {e}"
        finally:
            if conn is not None:
                conn.close()

    def _tool_hybrid_search(self, query: str, top_k: int = 6, source_filter: str = "") -> str:
        if not self.chunks:
            return "No unstructured documents indexed in this dataset."

        flt = source_filter.strip().lower()
        if flt:
            allowed_indices = [
                i for i, c in enumerate(self.chunks)
                if flt in c["metadata"]["source"].lower() or flt in c["metadata"]["type"].lower()
            ]
            if not allowed_indices:
                return f"No indexed chunks match source_filter='{source_filter}'."
            matching_sources = sorted({self.chunks[i]["metadata"]["source"] for i in allowed_indices})
            where_clause = {"source": {"$in": matching_sources}} if len(matching_sources) > 1 else {"source": matching_sources[0]}
            n_fetch = min(18, len(allowed_indices))
            vec_res = self.collection.query(query_texts=[query], n_results=n_fetch, where=where_clause)
        else:
            allowed_indices = list(range(len(self.chunks)))
            n_fetch = min(18, len(self.chunks))
            vec_res = self.collection.query(query_texts=[query], n_results=n_fetch)

        scores: dict[str, float] = {}
        for rank_v, doc_id in enumerate(vec_res["ids"][0]):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (60 + rank_v)

        if self.bm25:
            bm25_scores = self.bm25.get_scores(tokenize(query))
            ranked_indices = sorted(allowed_indices, key=lambda i: bm25_scores[i], reverse=True)[:18]
            for rank_b, idx in enumerate(ranked_indices):
                if bm25_scores[idx] > 0:
                    doc_id = self.chunks[idx]["id"]
                    scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (60 + rank_b)

        fused_ids = sorted(scores.keys(), key=lambda k: scores[k], reverse=True)[:18]
        id_map = {c["id"]: c for c in self.chunks}
        candidates = [id_map[doc_id] for doc_id in fused_ids]

        reranked = self.verifier.rerank_chunks(query, candidates, top_k=top_k)
        results = [
            f"--- SOURCE: {c['metadata']['source']} ({c['metadata']['locator']}) ---\n{c['text']}"
            for c in reranked
        ]
        return "\n\n".join(results) if results else "No matching document chunks found."

    @staticmethod
    def _json_window_bounds(lines: list[str], idx: int, rel_path: str) -> tuple[int, int]:
        line_s = lines[idx - 1].strip()
        # Single-line JSONL object: standard +/-8 line window
        if line_s.startswith("{") and (line_s.endswith("}") or line_s.endswith("},")):
            return max(1, idx - 8), min(len(lines), idx + 8)
        # Pretty-printed multi-line JSON: expand to nearest balanced { ... } up to +/-25 lines
        if rel_path.lower().endswith(".json"):
            w_start = idx
            depth = 0
            for j in range(idx, max(0, idx - 26), -1):
                ln = lines[j - 1]
                depth += ln.count("}") - ln.count("{")
                w_start = j
                if ln.lstrip().startswith("{") and depth <= 0:
                    break
            w_end = idx
            depth = 0
            for j in range(w_start, min(len(lines), idx + 25) + 1):
                ln = lines[j - 1]
                depth += ln.count("{") - ln.count("}")
                w_end = j
                if j >= idx and depth <= 0 and "}" in ln:
                    break
            return max(1, w_start), min(len(lines), max(w_end, idx + 4))
        return max(1, idx - 8), min(len(lines), idx + 8)

    def _tool_grep_exact(self, pattern: str, filename_contains: str = "", max_per_file: int = 3, max_total_windows: int = 18) -> str:
        try:
            rx = re.compile(pattern, re.IGNORECASE)
        except re.error:
            rx = re.compile(re.escape(pattern), re.IGNORECASE)

        file_summaries = []
        windows = []

        for rel_path in self.raw_files:
            if filename_contains and filename_contains.lower() not in rel_path.lower():
                continue
            full_p = self.dataset_path / rel_path
            try:
                lines = full_p.read_text(encoding="utf-8", errors="ignore").splitlines()
                matched_line_nums = [idx for idx, line in enumerate(lines, start=1) if rx.search(line)]
                if not matched_line_nums:
                    continue

                file_summaries.append(
                    f"- {rel_path}: {len(matched_line_nums)} matches at lines [{_compress_line_ranges(matched_line_nums)}]"
                )

                covered_until = 0
                file_hits = 0
                for idx in matched_line_nums:
                    if idx <= covered_until:
                        continue
                    if len(windows) >= max_total_windows:
                        break
                    w_start, w_end = self._json_window_bounds(lines, idx, rel_path)
                    covered_until = w_end

                    def _format_line(l_no: int) -> str:
                        raw_l = lines[l_no - 1]
                        if len(raw_l) > 600:
                            m = rx.search(raw_l)
                            if m:
                                s = max(0, m.start() - 500)
                                e = min(len(raw_l), m.end() + 500)
                                left_brace = raw_l.rfind("{", max(0, s - 400), m.start() + 1)
                                right_brace = raw_l.find("}", m.end(), min(len(raw_l), e + 400))
                                if left_brace != -1 and right_brace != -1:
                                    s, e = left_brace, right_brace + 1
                                raw_l = f"[offset {s}:{e}] " + ("..." if s > 0 else "") + raw_l[s:e] + ("..." if e < len(raw_l) else "")
                            else:
                                raw_l = raw_l[:600] + "..."
                        return f"{'>>>' if l_no == idx else '   '} L{l_no}: {raw_l}"

                    block = "\n".join(_format_line(l_no) for l_no in range(w_start, w_end + 1))
                    windows.append(f"=== {rel_path} (match at line {idx}) ===\n{block}")
                    file_hits += 1
                    if file_hits >= max_per_file:
                        break
            except Exception:
                continue

        if not file_summaries:
            return f"No exact matches found for '{pattern}'."

        header = "MATCH SUMMARY:\n" + "\n".join(file_summaries)
        body = "\n\n".join(windows)
        return f"{header}\n\n{body}"

    def _tool_read_lines(
        self, relative_path: str, start_line: int, end_line: int, char_offset: int = 0, char_limit: int = 4000
    ) -> str:
        target = (self.dataset_path / relative_path).resolve()
        if not str(target).startswith(str(self.dataset_path)) or not target.is_file():
            return f"File not found: {relative_path}"
        start_line = max(1, int(start_line))
        end_line = min(start_line + 150, int(end_line))
        char_offset = max(0, int(char_offset))
        char_limit = max(200, min(12000, int(char_limit)))

        out = []
        with open(target, "r", encoding="utf-8", errors="ignore") as f:
            for idx, line in enumerate(f, start=1):
                if start_line <= idx <= end_line:
                    txt = line.rstrip()
                    if len(txt) > char_limit or char_offset > 0:
                        slice_end = min(len(txt), char_offset + char_limit)
                        out.append(
                            f"L{idx} [chars {char_offset}:{slice_end} of {len(txt)}]: {txt[char_offset:slice_end]}"
                        )
                    else:
                        out.append(f"L{idx}: {txt}")
                elif idx > end_line:
                    break
        return "\n".join(out) if out else "Line range empty."

    @staticmethod
    def _compact_old_tool_messages(messages: list[dict], max_total_chars: int = 48000):
        total = sum(len(str(m.get("content", ""))) for m in messages)
        if total <= max_total_chars:
            return
        locator_rx = re.compile(
            r"(?:SOURCE:|MATCH SUMMARY:|Columns:|Table:|L\d+:|Page\s+\d+|\b[A-Z]{2,5}-\d{2,6})",
            re.IGNORECASE,
        )
        tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        for i in tool_indices[:-6]:
            content = str(messages[i].get("content", ""))
            if len(content) <= 1200:
                continue
            lines = content.splitlines()
            head = lines[:8]
            locator_lines = [ln for ln in lines[8:] if locator_rx.search(ln)]
            compacted = "\n".join(head + ["...[compacted non-locator lines]..."] + locator_lines[:35])
            messages[i]["content"] = compacted[:2400]

    def run(self, user_question: str, max_hops: int = 14) -> tuple[str, list[dict]]:
        self.last_audit_warnings = []
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "list_dataset_files",
                    "description": "List all files in the dataset directory (helpful for discovering attachments, logs, and docs).",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "describe_table",
                    "description": "Inspect the full CREATE TABLE DDL, row count, and 5 sample rows for any SQLite table.",
                    "parameters": {
                        "type": "object",
                        "properties": {"table_name": {"type": "string"}},
                        "required": ["table_name"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "execute_sql",
                    "description": "Execute a read-only SQLite SELECT query on all database, CSV, TSV, Excel, and JSON tables.",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "hybrid_search",
                    "description": "Semantic + BM25 + FlashRank reranked search across PDFs, DOCX, Markdown, TXT, Emails, and Slack messages.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "top_k": {"type": "integer", "default": 6},
                            "source_filter": {
                                "type": "string",
                                "default": "",
                                "description": "Optional substring filter on filename or type (e.g. 'pdf', 'emails', 'slack', 'docx').",
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "grep_exact",
                    "description": "Regex/exact search across raw logs (.log, .json, .jsonl, .csv, .txt, .md) returning match counts, line ranges, and context windows.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pattern": {"type": "string"},
                            "filename_contains": {"type": "string", "default": ""},
                        },
                        "required": ["pattern"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_lines",
                    "description": "Read exact 1-indexed lines (up to 150 lines) from any log, JSON, or text file; supports char_offset/char_limit for minified single-line JSON.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "relative_path": {"type": "string"},
                            "start_line": {"type": "integer"},
                            "end_line": {"type": "integer"},
                            "char_offset": {"type": "integer", "default": 0},
                            "char_limit": {"type": "integer", "default": 4000},
                        },
                        "required": ["relative_path", "start_line", "end_line"],
                    },
                },
            },
        ]

        file_list_preview = "\n".join(self.all_files[:80])
        if len(self.all_files) > 80:
            file_list_preview += f"\n... (+{len(self.all_files) - 80} more; call list_dataset_files)"

        messages: list[dict] = [
            {
                "role": "system",
                "content": (
                    f"{SYSTEM_PROMPT}\n\n"
                    f"DATASET FILES:\n{file_list_preview}\n\n"
                    f"AVAILABLE SQL DATABASE SCHEMA:\n{self.schema_summary}"
                ),
            },
            {"role": "user", "content": user_question},
        ]

        trace_log: list[dict] = []
        raw_outputs_for_audit: list[str] = []
        final_answer = ""

        for step in range(max_hops):
            self._compact_old_tool_messages(messages)
            resp = self._call_llm(
                model=self.model,
                messages=messages,
                tools=tools,
                temperature=0.0,
            )
            msg = resp.choices[0].message

            assistant_dict: dict = {"role": "assistant"}
            if msg.content:
                assistant_dict["content"] = msg.content
            elif not msg.tool_calls:
                assistant_dict["content"] = ""
            if msg.tool_calls:
                assistant_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in msg.tool_calls
                ]
            messages.append(assistant_dict)

            if not msg.tool_calls:
                final_answer = msg.content or ""
                break

            for tc in msg.tool_calls:
                fn_name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments) if tc.function.arguments else {}
                except Exception as parse_err:
                    args = {}
                    obs = f"Tool argument JSON error: {parse_err}. Please retry with valid JSON."
                else:
                    if fn_name == "list_dataset_files":
                        obs = self._tool_list_files()
                    elif fn_name == "describe_table":
                        obs = self._tool_describe_table(**args)
                    elif fn_name == "execute_sql":
                        obs = self._tool_execute_sql(**args)
                    elif fn_name == "hybrid_search":
                        obs = self._tool_hybrid_search(**args)
                    elif fn_name == "grep_exact":
                        obs = self._tool_grep_exact(**args)
                    elif fn_name == "read_lines":
                        obs = self._tool_read_lines(**args)
                    else:
                        obs = f"Unknown tool: {fn_name}"

                obs_clipped = obs[:15000]
                raw_outputs_for_audit.append(obs_clipped)
                trace_log.append({"hop": step + 1, "tool": fn_name, "args": args, "output": obs_clipped[:4000]})
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": obs_clipped})

        if not final_answer:
            messages.append({"role": "user", "content": "Synthesize your final evidence-backed report now."})
            final_resp = self._call_llm(model=self.model, messages=messages, temperature=0.0)
            final_answer = final_resp.choices[0].message.content or ""

        full_evidence_corpus = "\n".join(raw_outputs_for_audit)
        warnings = self.verifier.audit_citations(final_answer, full_evidence_corpus)
        if warnings:
            messages.append({"role": "assistant", "content": final_answer})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"CITATION AUDIT FAILED on: {', '.join(warnings)}. "
                        "Ensure every cited (filename, Page N / line N), numeric figure, and ID matches verbatim what appeared in the tool outputs above "
                        "(or remove unverified locators) and regenerate the complete 3-section report."
                    ),
                }
            )
            fixed_resp = self._call_llm(model=self.model, messages=messages, temperature=0.0)
            final_answer = fixed_resp.choices[0].message.content or final_answer
            warnings = self.verifier.audit_citations(final_answer, full_evidence_corpus)

        self.last_audit_warnings = warnings
        return final_answer, trace_log
