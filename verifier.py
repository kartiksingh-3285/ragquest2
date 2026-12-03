import os
import re
from pathlib import Path
from flashrank import Ranker, RerankRequest


class HybridRerankerAndVerifier:
    def __init__(self, cache_dir: str | None = None):
        resolved_cache = cache_dir or str(Path.home() / ".cache" / "flashrank")
        if (Path(resolved_cache) / "ms-marco-MiniLM-L-12-v2").exists():
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
        try:
            self.ranker = Ranker(model_name="ms-marco-MiniLM-L-12-v2", cache_dir=resolved_cache)
        except Exception:
            self.ranker = None

    def rerank_chunks(self, query: str, candidate_chunks: list[dict], top_k: int = 6) -> list[dict]:
        if not candidate_chunks:
            return []
        if self.ranker is None:
            return [{**c, "score": 0.0} for c in candidate_chunks[:top_k]]
        try:
            passages = [{"id": c["id"], "text": c["text"], "meta": c["metadata"]} for c in candidate_chunks]
            rerank_req = RerankRequest(query=query, passages=passages)
            ranked = self.ranker.rerank(rerank_req)[:top_k]
            return [{"id": r["id"], "text": r["text"], "metadata": r["meta"], "score": r["score"]} for r in ranked]
        except Exception:
            return [{**c, "score": 0.0} for c in candidate_chunks[:top_k]]

    @staticmethod
    def _line_in_text(ln_int: int, ln_str: str, text: str) -> bool:
        if re.search(rf"(?:\bline\s+{ln_str}\b|\bL{ln_str}:|\b{ln_str}:)", text, re.IGNORECASE):
            return True
        for start_s, end_s in re.findall(r"\b(\d{1,6})\s*[-–]\s*(\d{1,6})\b", text):
            if int(start_s) <= ln_int <= int(end_s):
                return True
        return False

    @staticmethod
    def _split_evidence_blocks(full_evidence_corpus: str) -> list[str]:
        # Split on chunk/grep headers so paired (filename, locator) checks inspect the same block
        blocks = re.split(r"(?=^--- SOURCE:|^=== |\nMATCH SUMMARY:)", full_evidence_corpus, flags=re.MULTILINE)
        return [b for b in blocks if b.strip()] or [full_evidence_corpus]

    @staticmethod
    def audit_citations(final_markdown: str, full_evidence_corpus: str) -> list[str]:
        """
        Deterministically verifies:
        1. Cited line numbers (line N, LN, [LOG: file:N])
        2. Cited PDF pages (Page N, #pN)
        3. Paired (filename, locator) co-occurrence for [DOC: file#pN] and [LOG: file:N]
        4. Cited alphanumeric IDs ([A-Z]{2,5}-digits)
        5. Multi-digit numeric figures (>= 4 digits) in Section 3 (Supporting Evidence)
        """
        warnings: list[str] = []
        blocks = HybridRerankerAndVerifier._split_evidence_blocks(full_evidence_corpus)

        # 1. Verify cited log line numbers
        cited_lines = set(
            re.findall(r"(?:(?<![A-Za-z0-9_])line\s+|(?<![A-Za-z0-9_])L)(\d{1,6})\b", final_markdown, re.IGNORECASE)
        )
        cited_lines.update(re.findall(r"\[LOG:\s*[^:\]]+:(\d{1,6})\]", final_markdown, re.IGNORECASE))
        for ln in sorted(cited_lines, key=int):
            if not HybridRerankerAndVerifier._line_in_text(int(ln), ln, full_evidence_corpus):
                warnings.append(f"Unverified line citation: line {ln}")

        # 2. Verify cited PDF page numbers
        cited_pages = set(re.findall(r"(?:\bPage\s+|#p)(\d{1,4})\b", final_markdown, re.IGNORECASE))
        for pg in sorted(cited_pages, key=int):
            if not re.search(rf"\bpage\s+{pg}\b", full_evidence_corpus, re.IGNORECASE):
                warnings.append(f"Unverified page citation: Page {pg}")

        # 3. Verify paired (filename, locator) co-occurrence for inline tags AND Markdown table pipe rows
        doc_pairs = set(re.findall(r"\[DOC:\s*([^\]#]+)#p(\d{1,4})\]", final_markdown, re.IGNORECASE))
        doc_pairs.update(
            re.findall(
                r"\|\s*[^|\n]*?\b([A-Za-z0-9_.\-/]+\.(?:pdf|docx))\b[^|\n]*\|\s*[^|\n]*?\b(?:Page\s+|#p)(\d{1,4})\b",
                final_markdown,
                re.IGNORECASE,
            )
        )
        for fname, pg in doc_pairs:
            base = Path(fname.strip()).name.lower()
            paired = any(
                base in blk.lower() and re.search(rf"\bpage\s+{pg}\b", blk, re.IGNORECASE)
                for blk in blocks
            )
            if not paired:
                warnings.append(f"Cross-file mismatch: {Path(fname.strip()).name} Page {pg} not paired in evidence")

        log_pairs = set(re.findall(r"\[LOG:\s*([^:\]]+):(\d{1,6})\]", final_markdown, re.IGNORECASE))
        log_pairs.update(
            re.findall(
                r"\|\s*[^|\n]*?\b([A-Za-z0-9_.\-/]+\.(?:json|jsonl|log|txt|md|csv|tsv))\b[^|\n]*\|\s*[^|\n]*?\bline\s+(\d{1,6})\b",
                final_markdown,
                re.IGNORECASE,
            )
        )
        for fname, ln in log_pairs:
            base = Path(fname.strip()).name.lower()
            paired = any(
                base in blk.lower() and HybridRerankerAndVerifier._line_in_text(int(ln), ln, blk)
                for blk in blocks
            )
            if not paired:
                warnings.append(f"Cross-file mismatch: {Path(fname.strip()).name} line {ln} not paired in evidence")

        # 4. Verify cited alphanumeric entity/message IDs
        ignore_prefixes = ("ISO-", "SHA-", "RFC-", "AES-", "TLS-", "HTTP-", "UTF-", "IEC-", "FACT-", "SEV-")
        cited_ids = set(re.findall(r"\b[A-Z]{2,5}-\d{2,6}(?:-\d{2,6})?\b", final_markdown))
        for cid in sorted(cited_ids):
            if cid.startswith(ignore_prefixes):
                continue
            if cid not in full_evidence_corpus:
                warnings.append(f"Unverified ID citation: {cid}")

        # 5. Verify significant numeric figures (>=4 digits) cited in Section 3 (Supporting Evidence)
        sec3_match = re.split(r"##\s*3\.\s*Supporting Evidence", final_markdown, flags=re.IGNORECASE)
        if len(sec3_match) > 1:
            sec3_text = sec3_match[1]
            corpus_digits_norm = re.sub(r"(?<=\d),(?=\d)", "", full_evidence_corpus)
            raw_nums = re.findall(r"(?<![A-Za-z0-9_\-.#:/])\b\d[\d,]{3,}\b(?![\-.]\d)", sec3_text)
            for raw_n in sorted(set(raw_nums)):
                norm_n = raw_n.replace(",", "")
                if not norm_n.isdigit():
                    continue
                val = int(norm_n)
                # Skip calendar years (2020-2035) and already-checked line numbers
                if 2020 <= val <= 2035 or norm_n in cited_lines:
                    continue
                if raw_n not in full_evidence_corpus and norm_n not in corpus_digits_norm:
                    warnings.append(f"Unverified numeric figure in Supporting Evidence: {raw_n}")

        return warnings
