import os
import sys
import json
import shutil
import tempfile
import argparse
from pathlib import Path
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ingest import ingest_dataset
from verifier import HybridRerankerAndVerifier
from agent import InvestigativeAgent


REGRESSION_PROMPTS = {
    "TEST 1: Multi-Line Log + Alias + Override Check": (
        "Investigate the S3 bucket ACL modification recorded in cloud_acl_audit.json around line 7108. "
        "Who performed it, did they have valid authorization in role_permissions at that timestamp, "
        "what policy in Cloud_Configuration_Standard.pdf did it violate, and was there any approval "
        "or incident discussion in Slack or Email?"
    ),
    "TEST 2: SQL Aggregation + Policy + Communications": (
        "Audit payout PAY-8801 and creator CR-208, and also list all creators with active DMCA strikes "
        "who received PAID payouts. Cross-check against MWI_Creator_Monetization_Policy_v4.pdf, "
        "emails.json, and slack/messages.json for any manual overrides."
    ),
    "TEST 3: Attachment-to-Email-to-CSV Join": (
        "Trace the alert in hdfc_fraud_alert_nov17.txt and the notice in dmca_notice_apex_audio_vortex.txt. "
        "Link each attachment to its parent email in emails.json, matching records in payment_gateway.csv "
        "or gifting_events.csv, and subsequent actions in moderation_audit.log."
    ),
    "TEST 4: Schedule Table + Incident Correlation": (
        "Who was on shift according to Moderation_Team_Shift_Schedule_Nov2026.pdf during the incident window "
        "of INC-2026-020 (or Incident_Postmortem_2026_012_Chat.pdf), and what actions did those staff members "
        "log in moderation_audit.log or Slack?"
    ),
    "TEST 5: Version Drift Across Policies and Minutes": (
        "Check if any monetization threshold, retention rule, or operational policy in "
        "MWI_Creator_Monetization_Policy_v4.pdf or Employee_Handbook_2026.pdf was amended or clarified in "
        "Q1_2026_Town_Hall_Minutes.pdf, Q2_2026_Town_Hall_Minutes.pdf, or release_checklist_q4_2026.md."
    ),
    "TEST 6: Zero-Hallucination Negative Trap": (
        "Find the executive email approval authorizing payout PAY-99999 for creator CR-999 "
        "and cite its exact email ID and log line number."
    ),
}


def run_loophole_acceptance_tests(dataset_dir: str = "./mwi_dataset-main", index_dir: str = "./rag_storage"):
    print("=== Rebuilding index on dataset ===")
    stats = ingest_dataset(dataset_dir, index_dir)
    print("Ingest stats:", stats)
    assert stats["tables_indexed"] >= 13, f"Expected >=13 tables, got {stats['tables_indexed']}"
    assert stats["chunks_indexed"] >= 1000, f"Expected >=1000 chunks (emails+slack+docs), got {stats['chunks_indexed']}"
    assert not stats["failed_files"], f"Unexpected failed files: {stats['failed_files']}"

    agent = InvestigativeAgent(dataset_dir, index_dir, "dummy-key", "https://api.openai.com/v1", "gpt-4o")

    # Verify emails & Slack are both indexed and searchable
    em_hit = agent._tool_hybrid_search("CR-208 PAY-8801 exception", top_k=3, source_filter="emails")
    assert "EM-0013" in em_hit or "EM-0014" in em_hit, f"Emails missing from index:\n{em_hit}"
    sl_hit = agent._tool_hybrid_search("AetherStream PAY-8801 blurry PAN", top_k=4, source_filter="slack")
    assert "SL-" in sl_hit, f"Slack messages missing from index:\n{sl_hit}"

    # Loophole 1: Alphabetical grep_exact starvation (search ERROR or CR-512 across ALL logs)
    res_l1 = agent._tool_grep_exact("CR-512")
    assert "logs/moderation_audit.log" in res_l1 or "logs/rtmp_ingest.log" in res_l1 or "logs/gifting_events.csv" in res_l1, (
        f"Loophole 1 failed: CR-512 missing from secondary logs:\n{res_l1[:500]}"
    )
    print("[PASS] Loophole 1: Multi-file grep_exact avoids alphabetical starvation")

    # Loophole 4: Cross-page PDF clause overlap with explicit origin attribution
    res_l4 = agent._tool_hybrid_search("KYC verification status PENDING REJECTED ineligible", top_k=3, source_filter="pdf")
    assert "Context from Page" in res_l4 and "cite Page" in res_l4, "Loophole 4 failed: Explicit overlap attribution missing"
    print("[PASS] Loophole 4: Adjacent PDF page overlap with origin attribution preserved")

    # Second-order #2: >5,000-line JSONL (cloud_acl_audit.json) flattened into SQLite with line_number
    sql_acl = agent._tool_execute_sql(
        "-- Count anonymous/external GET_OBJECT hits on the staging bucket\n"
        "SELECT COUNT(*) AS cnt, MIN(line_number) AS min_ln, MAX(line_number) AS max_ln "
        "FROM json_cloud_acl_audit WHERE resource LIKE '%mwi-staging-webrtc-sdk-01%' AND action = 'GET_OBJECT';"
    )
    assert "45" in sql_acl and "7219" in sql_acl and "7268" in sql_acl, f"Second-order #2 failed: {sql_acl}"
    assert "ERROR:" in agent._tool_execute_sql("DROP TABLE creators;"), "Read-only SQL guard failed"
    print("[PASS] Second-order #2 & #7: 8,000-line cloud_acl_audit.json in SQLite + SQL comment support")

    # Second-order #3: Pre-filtered ChromaDB source_filter (docx) avoids starvation
    res_docx = agent._tool_hybrid_search("onboarding checklist activation KYC", top_k=3, source_filter="docx")
    assert ".docx" in res_docx, f"Second-order #3 failed (docx starved): {res_docx}"
    print("[PASS] Second-order #3: Pre-filtered Chroma source_filter returns .docx chunks")

    # Loophole 5: Multi-column PDF table alignment (Moderation_Team_Shift_Schedule_Nov2026.pdf)
    res_l5 = agent._tool_hybrid_search("Shift A Shift B Shift C 08:00 16:00 Devika Nair", top_k=4, source_filter="Moderation_Team_Shift_Schedule")
    assert "|" in res_l5 and "Shift" in res_l5 and "EMP-" in res_l5, "Loophole 5 failed: Shift schedule tables missing"
    print("[PASS] Loophole 5: Layout-aware PDF table extraction verified on shift schedule")

    # Loophole 7/8/9: SQLite case-insensitive & non-Cartesian aggregation
    sql_l8 = agent._tool_execute_sql(
        "SELECT creator_id, net_inr FROM payouts WHERE creator_id = 'cr-208' COLLATE NOCASE AND CAST(REPLACE('4,20,000', ',', '') AS REAL) <= net_inr;"
    )
    assert "CR-208" in sql_l8 and "420000" in sql_l8, f"Loophole 8 failed: {sql_l8}"
    sql_l9 = agent._tool_execute_sql(
        "SELECT c.creator_id, "
        "(SELECT COALESCE(SUM(p.net_inr), 0) FROM payouts p WHERE p.creator_id = c.creator_id) AS total_net, "
        "(SELECT COUNT(*) FROM dmca_strikes d WHERE d.creator_id = c.creator_id) AS strike_cnt "
        "FROM creators c WHERE c.creator_id = 'CR-512';"
    )
    assert "CR-512" in sql_l9, f"Loophole 9 failed: {sql_l9}"
    print("[PASS] Loopholes 7-9: SQLite NOCASE, comma normalization & non-Cartesian CTEs")

    # Loophole 10: Compact schema summary <= 12,000 chars + describe_table
    schema_len = len((Path(index_dir) / "schema_summary.txt").read_text(encoding="utf-8"))
    assert schema_len <= 12000, f"Loophole 10 failed: schema_summary.txt is {schema_len} chars (>12000)"
    desc = agent._tool_describe_table("role_permissions")
    assert "permission_scope" in desc, f"Loophole 10 failed: describe_table returned {desc}"
    print(f"[PASS] Loophole 10: schema_summary.txt is {schema_len} chars (<=12,000) & describe_table works")

    # Loophole 13: Orphaned email attachment linked to parent email
    res_l13 = agent._tool_hybrid_search("hdfc_fraud_alert_nov17", top_k=3, source_filter="attachments")
    assert "Parent Email:" in res_l13, f"Loophole 13 failed: Parent Email banner missing:\n{res_l13}"
    print("[PASS] Loophole 13: Email attachment chunks enriched with Parent Email metadata")

    # Loophole 17 + Second-order #9/#10: Strict line/page/LOG + cross-file swap + numeric figure check
    w_coll = HybridRerankerAndVerifier.audit_citations("[LOG: cloud_acl_audit.json:71]", "=== logs/cloud_acl_audit.json (match at line 7108) ===\nL7108: foo")
    assert any("line 71" in w for w in w_coll), f"Loophole 17 collision failed: {w_coll}"
    w_swap = HybridRerankerAndVerifier.audit_citations(
        "[DOC: Cloud_Configuration_Standard.pdf#p3]",
        "--- SOURCE: documents/Employee_Handbook_2026.pdf (Page 3) ---\nPage 3 text\n--- SOURCE: documents/Cloud_Configuration_Standard.pdf (Page 2) ---\nPage 2 text",
    )
    assert any("Cross-file mismatch" in w for w in w_swap), f"Second-order #9 swap check failed: {w_swap}"
    w_tbl_swap = HybridRerankerAndVerifier.audit_citations(
        "| PDF | Cloud_Configuration_Standard.pdf | Page 3 | bad swap |",
        "--- SOURCE: documents/Employee_Handbook_2026.pdf (Page 3) ---\nPage 3 text\n--- SOURCE: documents/Cloud_Configuration_Standard.pdf (Page 2) ---\nPage 2 text",
    )
    assert any("Cross-file mismatch" in w for w in w_tbl_swap), f"Markdown table pipe swap check failed: {w_tbl_swap}"
    w_num = HybridRerankerAndVerifier.audit_citations(
        "## 3. Supporting Evidence\n| SQLite | payouts | PAY-8801 | Paid 4,50,000 INR |",
        "PAY-8801 net_inr 420000.0",
    )
    assert any("4,50,000" in w for w in w_num), f"Second-order #10 numeric check failed: {w_num}"
    w_ok = HybridRerankerAndVerifier.audit_citations(
        "[LOG: cloud_acl_audit.json:7108] [DOC: Cloud_Configuration_Standard.pdf#p2]\n## 3. Supporting Evidence\n| SQLite | payouts | PAY-8801 | Paid 4,20,000 INR |",
        "=== logs/cloud_acl_audit.json (match at line 7108) ===\nL7108: foo\n--- SOURCE: documents/Cloud_Configuration_Standard.pdf (Page 2) ---\nPage 2 of 3 PAY-8801 420000",
    )
    assert w_ok == [], f"Loophole 17 valid check failed: {w_ok}"
    print("[PASS] Loophole 17 + Second-order #9/#10: Cross-file pairing, numeric & line checks")

    # Synthetic sandbox tests for Loopholes 2, 3, and 6 (.xlsx, .tsv, .jsonl, minified JSON, >450KB JSON)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        tmp_ds = tmp_path / "ds"
        tmp_idx = tmp_path / "idx"
        tmp_ds.mkdir()

        # Loophole 2: Minified single-line JSON with keyword past char offset 5,000
        padding = "x" * 5200
        minified_obj = {"event": "PAD", "blob": padding, "target_event": {"id": "MIN-9001", "actor": "EMP-099", "action": "SECRET_ACL_TEST"}}
        (tmp_ds / "minified.json").write_text(json.dumps([minified_obj]), encoding="utf-8")

        # Loophole 3: >450 KB emails.json
        base_emails = json.loads((Path(dataset_dir) / "emails" / "emails.json").read_text(encoding="utf-8"))
        big_emails = list(base_emails)
        while len(json.dumps(big_emails)) < 480_000:
            clone = dict(base_emails[len(big_emails) % len(base_emails)])
            clone["email_id"] = f"EM-BIG-{len(big_emails)}"
            big_emails.append(clone)
        (tmp_ds / "emails_big.json").write_text(json.dumps(big_emails), encoding="utf-8")
        assert (tmp_ds / "emails_big.json").stat().st_size > 450_000

        # Loophole 6: .xlsx, .tsv, .jsonl, plus unsupported .bin
        # Second-order #1 & #6: Two .db files with colliding table names + .xlsx/.tsv/.jsonl + unsupported .bin
        import sqlite3
        for db_name, val in [("north.db", "NORTH_ROW"), ("south.db", "SOUTH_ROW")]:
            c = sqlite3.connect(tmp_ds / db_name)
            c.execute("CREATE TABLE transactions (id TEXT, region TEXT)")
            c.execute("INSERT INTO transactions VALUES ('T1', ?)", (val,))
            c.commit()
            c.close()

        # Pretty-printed 25-line JSON object test (Second-order #6)
        pretty_obj = [{"id": "PRT-1", **{f"field_{k}": f"val_{k}" for k in range(18)}, "secret": "PRETTY_TARGET_EVENT"}]
        (tmp_ds / "pretty.json").write_text(json.dumps(pretty_obj, indent=2), encoding="utf-8")

        pd.DataFrame([{"id": "X1", "val": 100}]).to_excel(tmp_ds / "sheet.xlsx", index=False)
        (tmp_ds / "events.tsv").write_text("id\tstatus\nT1\tOK\n", encoding="utf-8")
        (tmp_ds / "audit.jsonl").write_text('{"id": "JL-1", "msg": "jsonl ok"}\n', encoding="utf-8")
        (tmp_ds / "ignored.bin").write_bytes(b"\x00\x01\x02")

        tmp_stats = ingest_dataset(str(tmp_ds), str(tmp_idx))
        assert tmp_stats["tables_indexed"] >= 6, f"Loophole 6 / Multi-DB failed: {tmp_stats}"
        assert "ignored.bin" in tmp_stats["unsupported_files"], "Loophole 6 failed: unsupported file not reported"

        tmp_agent = InvestigativeAgent(str(tmp_ds), str(tmp_idx), "dummy", "https://api.openai.com/v1", "gpt-4o")
        db_both = tmp_agent._tool_execute_sql("SELECT region FROM transactions UNION ALL SELECT region FROM transactions_2;")
        assert "NORTH_ROW" in db_both and "SOUTH_ROW" in db_both, f"Second-order #1 multi-DB failed: {db_both}"

        res_pretty = tmp_agent._tool_grep_exact("PRETTY_TARGET_EVENT", filename_contains="pretty")
        assert "PRT-1" in res_pretty and "field_0" in res_pretty, f"Second-order #6 pretty JSON window failed:\n{res_pretty}"
        res_l2 = tmp_agent._tool_grep_exact("SECRET_ACL_TEST", filename_contains="minified")
        assert "MIN-9001" in res_l2 and "EMP-099" in res_l2, f"Loophole 2 failed:\n{res_l2}"

        res_l3 = tmp_agent._tool_hybrid_search("EM-BIG-210", top_k=3)
        assert "EM-BIG-" in res_l3, f"Loophole 3 failed on >450KB JSON:\n{res_l3}"
        print("[PASS] Loopholes 2, 3, 6: Minified JSON offset, >450KB JSON indexing, and .xlsx/.tsv/.jsonl + unsupported reporting")

    print("\nALL OFFLINE LOOPHOLE ACCEPTANCE TESTS PASSED!")


def run_live_regression(dataset_dir: str, index_dir: str, api_key: str, base_url: str, model: str):
    agent = InvestigativeAgent(dataset_dir, index_dir, api_key, base_url, model)
    for name, prompt in REGRESSION_PROMPTS.items():
        print(f"\n==================== {name} ====================")
        ans, trace = agent.run(prompt, max_hops=10)
        print(f"Tool calls: {len(trace)}")
        print(ans)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CyberQuest RAG Loophole & Regression Suite")
    parser.add_argument("--dataset", default="./mwi_dataset-main")
    parser.add_argument("--index", default="./rag_storage")
    parser.add_argument("--live", action="store_true", help="Also run all 6 regression prompts against live LLM API")
    parser.add_argument("--base-url", default="https://generativelanguage.googleapis.com/v1beta/openai/")
    parser.add_argument("--model", default="gemini-2.5-pro")
    args = parser.parse_args()

    run_loophole_acceptance_tests(args.dataset, args.index)

    if args.live:
        key = os.getenv("LLM_API_KEY") or os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("GROQ_API_KEY")
        if not key:
            raise SystemExit("Set LLM_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY / GROQ_API_KEY to run --live.")
        run_live_regression(args.dataset, args.index, key, args.base_url, args.model)
