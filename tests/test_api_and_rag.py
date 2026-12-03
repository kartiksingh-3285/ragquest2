"""Integration and unit tests for the FastAPI endpoints and RAG service."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    uploads = tmp_path / "uploads"
    index = tmp_path / "rag_storage"
    sample = tmp_path / "sample_missing"
    monkeypatch.setenv("RAG_UPLOAD_DIR", str(uploads))
    monkeypatch.setenv("RAG_INDEX_DIR", str(index))
    monkeypatch.setenv("RAG_DATASET_DIR", str(uploads))
    monkeypatch.setenv("RAG_SAMPLE_DATASET_DIR", str(sample))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    app = create_app(Settings())
    return TestClient(app)


def test_health_and_empty_workspace(isolated_client: TestClient) -> None:
    health = isolated_client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    ws = isolated_client.get("/api/workspace")
    assert ws.status_code == 200
    data = ws.json()
    assert data["active_source"] == "uploads"
    assert data["has_env_api_key"] is False
    assert data["stats"]["total_files"] == 0

    chat_empty = isolated_client.post("/api/chat", json={"question": "Hello?"})
    assert chat_empty.status_code == 400
    assert "Upload at least one document" in chat_empty.json()["detail"]


def test_upload_list_retrieval_qa_and_delete(isolated_client: TestClient) -> None:
    md_content = (
        "# Security Policy\n\n"
        "Audit logs must be retained for 365 days in immutable object storage.\n"
        "Payouts above 100000 INR require dual finance sign-off.\n"
    ).encode("utf-8")
    csv_content = b"id,department,budget\nD1,Security,500000\nD2,Finance,300000\n"
    bad_content = b"\x00\x01\x02"

    res = isolated_client.post(
        "/api/documents/upload",
        files=[
            ("files", ("security_policy.md", md_content, "text/markdown")),
            ("files", ("budgets.csv", csv_content, "text/csv")),
            ("files", ("binary.exe", bad_content, "application/octet-stream")),
            ("files", ("../secret.txt", b"should sanitize", "text/plain")),
        ],
    )
    assert res.status_code == 200
    body = res.json()
    statuses = {r["filename"]: r["status"] for r in body["results"]}
    assert statuses["security_policy.md"] == "uploaded"
    assert statuses["budgets.csv"] == "uploaded"
    assert statuses["binary.exe"] == "skipped"
    # Path traversal prefix stripped safely to single filename
    assert statuses["secret.txt"] == "uploaded"

    docs = isolated_client.get("/api/documents")
    assert docs.status_code == 200
    doc_names = {d["name"] for d in docs.json()}
    assert {"security_policy.md", "budgets.csv", "secret.txt"} <= doc_names

    # Retrieval-only mode (no API key configured) returns grounded citations
    qa = isolated_client.post(
        "/api/chat",
        json={"question": "How long must audit logs be retained?"},
    )
    assert qa.status_code == 200
    qa_data = qa.json()
    assert qa_data["used_llm"] is False
    assert len(qa_data["citations"]) >= 1
    assert any(c["filename"] == "security_policy.md" for c in qa_data["citations"])
    assert "365 days" in qa_data["answer"]

    # Delete a document and verify index updates
    del_res = isolated_client.delete("/api/documents/secret.txt")
    assert del_res.status_code == 200
    docs_after = isolated_client.get("/api/documents").json()
    assert all(d["name"] != "secret.txt" for d in docs_after)


def test_llm_chat_with_mocked_openai_and_citations(isolated_client: TestClient) -> None:
    notes = json.dumps(
        [
            {
                "id": "NOTE-101",
                "title": "Disaster Recovery RTO",
                "body": "Primary streaming cluster recovery time objective (RTO) is 15 minutes.",
            }
        ]
    ).encode("utf-8")

    up = isolated_client.post(
        "/api/documents/upload",
        files=[("files", ("dr_notes.json", notes, "application/json"))],
    )
    assert up.status_code == 200

    fake_resp = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="The primary streaming cluster RTO is 15 minutes [1]."
                )
            )
        ]
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = fake_resp

    with patch("backend.service.OpenAI", return_value=mock_client):
        res = isolated_client.post(
            "/api/chat",
            json={
                "question": "What is the disaster recovery RTO?",
                "api_key": "test-session-key",
                "provider": "openai",
                "model": "gpt-4o-mini",
            },
        )

    assert res.status_code == 200
    payload = res.json()
    assert payload["used_llm"] is True
    assert "15 minutes" in payload["answer"]
    assert payload["citations"][0]["filename"] == "dr_notes.json"
    # Ensure API key is never leaked in response
    assert "test-session-key" not in json.dumps(payload)


def test_delete_path_traversal_rejected(isolated_client: TestClient) -> None:
    res_encoded = isolated_client.delete("/api/documents/..%2F..%2Fetc%2Fpasswd")
    assert res_encoded.status_code == 404
    res_raw = isolated_client.delete("/api/documents/../../etc/passwd")
    assert res_raw.status_code in (400, 404, 405)
