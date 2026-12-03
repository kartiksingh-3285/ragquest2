import os
import re
import json
import pickle
import sqlite3
import shutil
from pathlib import Path
import pandas as pd
import pymupdf
import docx

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
import chromadb
from rank_bm25 import BM25Okapi


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z0-9_\-./:@]+", text.lower())


def _safe_table_name(name: str, existing_lower: set[str]) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_]", "_", name.lower()).strip("_") or "table"
    candidate = clean
    idx = 2
    while candidate.lower() in existing_lower:
        candidate = f"{clean}_{idx}"
        idx += 1
    existing_lower.add(candidate.lower())
    return candidate


def _stringify_nested(val):
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return val


def _records_to_sqlite(records: list[dict], line_numbers: list[int], tbl_name: str, conn: sqlite3.Connection) -> bool:
    if not records:
        return False
    try:
        df = pd.json_normalize(records, max_level=2)
        if df.empty:
            return False
        for col in df.columns:
            if df[col].dtype == object:
                df[col] = df[col].map(_stringify_nested)
        df.insert(0, "line_number", line_numbers)
        df.to_sql(tbl_name, conn, if_exists="replace", index=False)
        return True
    except Exception:
        return False


def _resolve_slack_maps(dataset_path: Path) -> tuple[dict[str, str], dict[str, str]]:
    slack_users: dict[str, str] = {}
    slack_channels: dict[str, str] = {}

    for u_file in dataset_path.rglob("*users*.json"):
        try:
            data = json.loads(u_file.read_text(encoding="utf-8", errors="ignore"))
            items = data if isinstance(data, list) else (data.values() if isinstance(data, dict) else [])
            for u in items:
                if not isinstance(u, dict):
                    continue
                uid = u.get("user_id") or u.get("id")
                if uid:
                    name = u.get("real_name") or u.get("name") or u.get("display_name") or uid
                    details = [x for x in [u.get("emp_id"), u.get("email"), u.get("role")] if x]
                    label = f"{name} ({', '.join(details)})" if details else str(name)
                    slack_users[str(uid)] = label
        except Exception:
            pass

    for c_file in dataset_path.rglob("*channels*.json"):
        try:
            data = json.loads(c_file.read_text(encoding="utf-8", errors="ignore"))
            items = data if isinstance(data, list) else (data.values() if isinstance(data, dict) else [])
            for c in items:
                if not isinstance(c, dict):
                    continue
                cid = c.get("channel_id") or c.get("id")
                if cid:
                    cname = c.get("channel_name") or c.get("name") or cid
                    cname_str = str(cname) if str(cname).startswith("#") else f"#{cname}"
                    slack_channels[str(cid)] = cname_str
        except Exception:
            pass

    return slack_users, slack_channels


def _build_attachment_parent_map(dataset_path: Path) -> dict[str, str]:
    attachment_parents: dict[str, str] = {}
    for em_file in dataset_path.rglob("*email*.json"):
        try:
            em_data = json.loads(em_file.read_text(encoding="utf-8", errors="ignore"))
            em_list = em_data if isinstance(em_data, list) else (em_data.get("emails", []) if isinstance(em_data, dict) else [])
            for em in em_list:
                if not isinstance(em, dict):
                    continue
                em_id = em.get("email_id") or em.get("id") or "unknown"
                sender = em.get("sender") or em.get("from") or "unknown"
                recips = em.get("recipients") or em.get("to") or []
                ts = em.get("timestamp_utc") or em.get("date") or ""
                subj = em.get("subject") or ""
                atts = em.get("attachments") or []
                if isinstance(atts, str):
                    atts = [atts]
                for att in atts:
                    att_name = Path(str(att)).name
                    attachment_parents[att_name] = (
                        f"[Parent Email: {em_id} | From: {sender} | To: {recips} | Date: {ts} | Subject: {subj}]"
                    )
        except Exception:
            pass
    return attachment_parents


def _extract_pdf_page_content(page: pymupdf.Page, page_idx: int) -> tuple[str, bool]:
    page_text = page.get_text("text", sort=True) or ""
    table_blocks = []
    try:
        tabs = page.find_tables()
        for t_idx, tab in enumerate(tabs.tables, start=1):
            md = tab.to_markdown()
            if md:
                md_clean = md.replace("<br>", " ")
                table_blocks.append(f"[Table {t_idx} on Page {page_idx}]\n{md_clean}")
    except Exception:
        pass

    combined = page_text
    if table_blocks:
        combined = f"{page_text}\n\n" + "\n\n".join(table_blocks)

    if len(combined.strip()) >= 30:
        return combined, False

    try:
        import pytesseract
        from PIL import Image
        import io

        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        ocr_text = pytesseract.image_to_string(img) or ""
        if len(ocr_text.strip()) >= 30:
            return f"[OCR Page {page_idx}]\n{ocr_text}", False
    except Exception:
        pass

    return (
        f"[Note: Page {page_idx} has <30 chars of extractable text and appears scanned/image-only.]",
        True,
    )


def ingest_dataset(dataset_dir: str, index_dir: str = "./rag_storage") -> dict:
    dataset_path = Path(dataset_dir).resolve()
    if not dataset_path.exists() or not dataset_path.is_dir():
        raise FileNotFoundError(f"Dataset directory not found: {dataset_path}")

    out_path = Path(index_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    for artifact in ("workspace.db", "schema_summary.txt", "bm25_store.pkl"):
        p = out_path / artifact
        if p.exists():
            p.unlink(missing_ok=True)

    unsupported_files: list[str] = []
    failed_files: list[str] = []

    workspace_db = out_path / "workspace.db"
    conn = sqlite3.connect(workspace_db)
    try:
        used_tables_lower: set[str] = set()
        table_sources: dict[str, str] = {}

        # 1. Load existing SQLite DBs + CSVs + TSVs + Excel sheets into unified workspace.db
        for db_file in sorted(list(dataset_path.rglob("*.db")) + list(dataset_path.rglob("*.sqlite"))):
            rel = db_file.relative_to(dataset_path).as_posix()
            src_conn = None
            try:
                src_conn = sqlite3.connect(db_file)
                tables = src_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
                for (tbl,) in tables:
                    target_tbl = _safe_table_name(tbl, used_tables_lower) if tbl.lower() in used_tables_lower else tbl
                    used_tables_lower.add(target_tbl.lower())
                    table_sources[target_tbl] = rel
                    df = pd.read_sql_query(f'SELECT * FROM "{tbl}"', src_conn)
                    df.to_sql(target_tbl, conn, if_exists="replace", index=False)
            except Exception as exc:
                failed_files.append(f"{rel} ({exc})")
            finally:
                if src_conn is not None:
                    src_conn.close()

        for csv_file in sorted(dataset_path.rglob("*.csv")):
            rel = csv_file.relative_to(dataset_path).as_posix()
            try:
                tbl_name = _safe_table_name("csv_" + csv_file.stem, used_tables_lower)
                df = pd.read_csv(csv_file, low_memory=False, encoding="utf-8", encoding_errors="replace")
                df.to_sql(tbl_name, conn, if_exists="replace", index=False)
                table_sources[tbl_name] = rel
            except Exception as exc:
                failed_files.append(f"{rel} ({exc})")

        for tsv_file in sorted(dataset_path.rglob("*.tsv")):
            rel = tsv_file.relative_to(dataset_path).as_posix()
            try:
                tbl_name = _safe_table_name("tsv_" + tsv_file.stem, used_tables_lower)
                df = pd.read_csv(tsv_file, sep="\t", low_memory=False, encoding="utf-8", encoding_errors="replace")
                df.to_sql(tbl_name, conn, if_exists="replace", index=False)
                table_sources[tbl_name] = rel
            except Exception as exc:
                failed_files.append(f"{rel} ({exc})")

        for xls_file in sorted(list(dataset_path.rglob("*.xlsx")) + list(dataset_path.rglob("*.xls"))):
            rel = xls_file.relative_to(dataset_path).as_posix()
            try:
                sheets = pd.read_excel(xls_file, sheet_name=None)
                for sheet_name, df in sheets.items():
                    tbl_name = _safe_table_name(f"xls_{xls_file.stem}_{sheet_name}", used_tables_lower)
                    df.to_sql(tbl_name, conn, if_exists="replace", index=False)
                    table_sources[tbl_name] = rel
            except Exception as exc:
                failed_files.append(f"{rel} ({exc})")

        # 2. Preload Slack lookup maps & email-to-attachment parent map
        slack_users, slack_channels = _resolve_slack_maps(dataset_path)
        attachment_parents = _build_attachment_parent_map(dataset_path)

        # 3. Extract bounded chunks for Hybrid Search, flatten JSON/JSONL to SQLite, & track raw files
        chunks: list[dict] = []
        raw_searchable_files: list[str] = []
        all_files: list[str] = []

        def add_chunk(text: str, meta: dict):
            clean = text.strip()
            if len(clean) < 15:
                return
            for part_idx, start in enumerate(range(0, len(clean), 1900), start=1):
                part = clean[start : start + 2200]
                loc = meta["locator"] if part_idx == 1 else f"{meta['locator']} (part {part_idx})"
                chunks.append(
                    {
                        "id": f"doc_{len(chunks)}",
                        "text": part,
                        "metadata": {**{k: str(v) for k, v in meta.items()}, "locator": loc},
                    }
                )

        def enrich_record(rec: dict) -> dict:
            rec_copy = dict(rec)
            uid = rec_copy.get("user_id") or rec_copy.get("user")
            if uid and str(uid) in slack_users:
                rec_copy["resolved_user"] = slack_users[str(uid)]
            cid = rec_copy.get("channel_id") or rec_copy.get("channel")
            if cid and str(cid) in slack_channels:
                rec_copy["resolved_channel"] = slack_channels[str(cid)]
            return rec_copy

        supported_exts = {
            ".db", ".sqlite", ".csv", ".tsv", ".xlsx", ".xls",
            ".pdf", ".docx", ".md", ".txt", ".log", ".json", ".jsonl", ".yaml", ".yml",
        }
        raw_exts = {".log", ".json", ".jsonl", ".txt", ".md", ".csv", ".tsv", ".yaml", ".yml"}

        for file_path in sorted(dataset_path.rglob("*")):
            if not file_path.is_file():
                continue
            rel_path = file_path.relative_to(dataset_path).as_posix()
            all_files.append(rel_path)
            ext = file_path.suffix.lower()

            if ext not in supported_exts:
                unsupported_files.append(rel_path)
                continue

            if ext in raw_exts:
                raw_searchable_files.append(rel_path)

            try:
                if ext == ".pdf":
                    doc = pymupdf.open(file_path)
                    prev_tail = ""
                    for page_idx, page in enumerate(doc, start=1):
                        page_content, is_scanned = _extract_pdf_page_content(page, page_idx)
                        if is_scanned:
                            add_chunk(
                                f"[{rel_path} | Page {page_idx}]\n{page_content}",
                                {"source": rel_path, "type": "pdf", "locator": f"Page {page_idx}"},
                            )
                            prev_tail = ""
                            continue
                        prefix = (
                            f"[Context from Page {page_idx - 1} — cite Page {page_idx - 1} if using this snippet]:\n"
                            f"{prev_tail}\n[Start of Page {page_idx}]:\n"
                            if prev_tail
                            else ""
                        )
                        combined = prefix + page_content
                        for start in range(0, len(combined), 1700):
                            snippet = combined[start : start + 2000]
                            add_chunk(
                                f"[{rel_path} | Page {page_idx}]\n{snippet}",
                                {"source": rel_path, "type": "pdf", "locator": f"Page {page_idx}"},
                            )
                        prev_tail = page_content[-300:].strip()
                    doc.close()

                elif ext == ".docx":
                    d = docx.Document(file_path)
                    blocks = [p.text for p in d.paragraphs if p.text.strip()]
                    for t in d.tables:
                        for row in t.rows:
                            blocks.append(" | ".join(c.text.strip().replace("\n", " ") for c in row.cells))
                    full_text = "\n".join(blocks)
                    for idx, start in enumerate(range(0, len(full_text), 1700), start=1):
                        add_chunk(
                            f"[{rel_path} | Section {idx}]\n{full_text[start : start + 2000]}",
                            {"source": rel_path, "type": "docx", "locator": f"Section {idx}"},
                        )

                elif ext in {".md", ".txt"}:
                    lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    parent_banner = attachment_parents.get(file_path.name, "")
                    step = 40
                    for i in range(0, len(lines), step):
                        end = min(len(lines), i + step + 5)
                        block = "\n".join(f"L{i + j + 1}: {l}" for j, l in enumerate(lines[i:end]))
                        loc = f"lines {i + 1}-{end}"
                        header = f"[{rel_path} | {loc}]" + (f"\n{parent_banner}" if parent_banner else "")
                        add_chunk(
                            f"{header}\n{block}",
                            {"source": rel_path, "type": "text", "locator": loc},
                        )

                elif ext in {".json", ".jsonl"}:
                    raw_text = file_path.read_text(encoding="utf-8", errors="ignore")
                    line_count = raw_text.count("\n") + 1
                    parsed_as_json = False

                    if ext == ".json":
                        try:
                            raw = json.loads(raw_text)
                            parsed_as_json = True
                            if isinstance(raw, list):
                                records = raw
                            elif isinstance(raw, dict):
                                list_val = next((v for v in raw.values() if isinstance(v, list)), None)
                                if list_val is not None:
                                    records = list_val
                                elif raw and all(isinstance(v, dict) for v in raw.values()):
                                    records = [{"id": k, **v} for k, v in raw.items()]
                                else:
                                    records = [raw]
                            else:
                                records = []

                            dict_records = [enrich_record(r) for r in records if isinstance(r, dict)]
                            if 1 < len(dict_records) <= 100_000:
                                j_tbl = _safe_table_name("json_" + file_path.stem, used_tables_lower)
                                if _records_to_sqlite(dict_records, list(range(1, len(dict_records) + 1)), j_tbl, conn):
                                    table_sources[j_tbl] = rel_path

                            if len(dict_records) <= 5000:
                                for idx, rec_copy in enumerate(dict_records):
                                    rec_id = (
                                        rec_copy.get("message_id")
                                        or rec_copy.get("email_id")
                                        or rec_copy.get("id")
                                        or rec_copy.get("event_id")
                                        or rec_copy.get("ts")
                                        or f"record_{idx + 1}"
                                    )
                                    add_chunk(
                                        f"[{rel_path} | ID: {rec_id}]\n{json.dumps(rec_copy, ensure_ascii=False)}",
                                        {"source": rel_path, "type": "json", "locator": f"ID {rec_id}"},
                                    )
                        except Exception:
                            parsed_as_json = False

                    if not parsed_as_json:
                        jsonl_records: list[dict] = []
                        jsonl_lines: list[int] = []
                        for line_no, line in enumerate(raw_text.splitlines(), start=1):
                            line_s = line.strip()
                            if not line_s:
                                continue
                            try:
                                rec = json.loads(line_s)
                                if isinstance(rec, dict):
                                    rec = enrich_record(rec)
                                    if len(jsonl_records) < 100_000:
                                        jsonl_records.append(rec)
                                        jsonl_lines.append(line_no)
                                if line_count <= 3000:
                                    add_chunk(
                                        f"[{rel_path} | line {line_no}]\nL{line_no}: {json.dumps(rec, ensure_ascii=False)}",
                                        {"source": rel_path, "type": "jsonl", "locator": f"line {line_no}"},
                                    )
                            except Exception:
                                if line_count <= 3000:
                                    add_chunk(
                                        f"[{rel_path} | line {line_no}]\nL{line_no}: {line_s}",
                                        {"source": rel_path, "type": "jsonl", "locator": f"line {line_no}"},
                                    )
                        if jsonl_records:
                            j_tbl = _safe_table_name("json_" + file_path.stem, used_tables_lower)
                            if _records_to_sqlite(jsonl_records, jsonl_lines, j_tbl, conn):
                                table_sources[j_tbl] = rel_path
            except Exception as exc:
                failed_files.append(f"{rel_path} ({exc})")

        # Build compact runtime DDL + row count + source file + sample rows capped at <= 12,000 chars
        all_tables = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
        schema_parts: list[str] = []
        total_len = 0
        include_samples = len(all_tables) <= 22
        for tbl_name, ddl in all_tables:
            row_count = conn.execute(f'SELECT COUNT(*) FROM "{tbl_name}"').fetchone()[0]
            src_note = f" [source: {table_sources[tbl_name]}]" if tbl_name in table_sources else ""
            block = f"### Table: {tbl_name} ({row_count} rows){src_note}\n{ddl}"
            if include_samples and total_len < 9000:
                sample_df = pd.read_sql_query(f'SELECT * FROM "{tbl_name}" LIMIT 2', conn)
                if not sample_df.empty:
                    for col in sample_df.columns:
                        sample_df[col] = sample_df[col].astype(str).str.slice(0, 55)
                    sample_md = sample_df.to_markdown(index=False)
                else:
                    sample_md = "(0 rows)"
                block += f"\nSample rows:\n{sample_md}"
            if total_len + len(block) > 11800:
                cols_info = [r[1] for r in conn.execute(f'PRAGMA table_info("{tbl_name}")').fetchall()]
                block = (
                    f"### Table: {tbl_name} ({row_count} rows){src_note} — "
                    f"columns: {', '.join(cols_info)} (call describe_table for details)"
                )
            schema_parts.append(block)
            total_len += len(block) + 2
    finally:
        conn.close()

    schema_text = "\n\n".join(schema_parts)
    if len(schema_text) > 12000:
        schema_text = schema_text[:11900] + "\n...(truncated at 12,000 chars; call describe_table)"
    (out_path / "schema_summary.txt").write_text(schema_text, encoding="utf-8")

    # 4. Build ChromaDB Vector Store + BM25 Index
    chroma_dir = out_path / "chroma"
    try:
        chroma_client = chromadb.PersistentClient(path=str(chroma_dir))
        try:
            chroma_client.delete_collection(name="investigative_docs")
        except Exception:
            pass
    except Exception:
        if chroma_dir.exists():
            shutil.rmtree(chroma_dir, ignore_errors=True)
        chroma_client = chromadb.PersistentClient(path=str(chroma_dir))
    collection = chroma_client.get_or_create_collection(name="investigative_docs")

    for i in range(0, len(chunks), 200):
        batch = chunks[i : i + 200]
        collection.add(
            ids=[c["id"] for c in batch],
            documents=[c["text"] for c in batch],
            metadatas=[c["metadata"] for c in batch],
        )

    tokenized_corpus = [tokenize(c["text"]) for c in chunks]
    bm25 = BM25Okapi(tokenized_corpus) if tokenized_corpus else None

    with open(out_path / "bm25_store.pkl", "wb") as f:
        pickle.dump(
            {
                "bm25": bm25,
                "chunks": chunks,
                "raw_files": raw_searchable_files,
                "all_files": all_files,
                "unsupported_files": unsupported_files,
                "failed_files": failed_files,
                "dataset_dir": str(dataset_path),
            },
            f,
        )

    return {
        "tables_indexed": len(all_tables),
        "chunks_indexed": len(chunks),
        "raw_log_files": len(raw_searchable_files),
        "total_files": len(all_files),
        "unsupported_files": unsupported_files,
        "failed_files": failed_files,
    }
