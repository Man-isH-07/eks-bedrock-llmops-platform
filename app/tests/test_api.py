"""Offline unit tests for the FastAPI RAG service (no Qdrant or AWS required)."""

import json

import pytest
from fastapi.testclient import TestClient

from src.main import create_app
from src.vectorstore import RetrievedChunk, chunk_text


class FakeVectorStore:
    """In-memory stand-in for Qdrant VectorStore during unit tests."""

    def __init__(self, healthy: bool = True) -> None:
        self.healthy = healthy
        self.docs: list[tuple[str, str, int, str]] = []

    def is_healthy(self) -> bool:
        return self.healthy

    def upsert_chunks(self, doc_id: str, filename: str, chunks: list[str]) -> int:
        for idx, text in enumerate(chunks):
            self.docs.append((doc_id, filename, idx, text))
        return len(chunks)

    def search(self, query: str, top_k: int = 3) -> list[RetrievedChunk]:
        hits = [
            RetrievedChunk(text=text, filename=fname, chunk_index=idx, score=0.95)
            for _, fname, idx, text in self.docs[:top_k]
        ]
        return hits


@pytest.fixture()
def client() -> TestClient:
    app = create_app()
    with TestClient(app) as tc:
        app.state.vector_store = FakeVectorStore(healthy=True)
        yield tc


def test_ui_serves_html(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Bedrock RAG Platform" in resp.text


def test_healthz(client: TestClient) -> None:
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readyz_healthy_and_unhealthy(client: TestClient) -> None:
    assert client.get("/readyz").status_code == 200

    client.app.state.vector_store.healthy = False
    resp = client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["status"] == "not_ready"


def test_ingest_and_non_streaming_query_updates_metrics(client: TestClient) -> None:
    ingest_resp = client.post(
        "/ingest",
        json={
            "filename": "eks-pod-identity.md",
            "content": "EKS Pod Identity uses pods.eks.amazonaws.com with sts:TagSession for ABAC.",
        },
    )
    assert ingest_resp.status_code == 200
    assert ingest_resp.json()["chunks_indexed"] == 1

    query_resp = client.post(
        "/query",
        json={"question": "How does EKS Pod Identity work?", "stream": False},
    )
    assert query_resp.status_code == 200
    body = query_resp.json()
    assert "Mock Bedrock Answer" in body["answer"]
    assert body["sources"][0]["filename"] == "eks-pod-identity.md"
    assert body["input_tokens"] > 0
    assert body["output_tokens"] > 0
    assert body["estimated_cost_usd"] > 0

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    metrics_text = metrics_resp.text
    for metric_name in (
        "llm_input_tokens_total",
        "llm_output_tokens_total",
        "llm_ttft_seconds_bucket",
        "llm_estimated_cost_usd_total",
    ):
        assert metric_name in metrics_text


def test_streaming_query_sse_events(client: TestClient) -> None:
    client.post(
        "/ingest",
        json={
            "filename": "runbook.md",
            "content": "Always tear down LoadBalancers before destroy.",
        },
    )

    with client.stream("POST", "/query", json={"question": "Teardown rule?", "stream": True}) as r:
        assert r.status_code == 200
        events = [
            json.loads(line.removeprefix("data: "))
            for line in r.iter_lines()
            if line.startswith("data: ")
        ]

    event_types = [e["type"] for e in events]
    assert event_types[0] == "sources"
    assert "delta" in event_types
    assert event_types[-1] == "done"
    assert events[-1]["estimated_cost_usd"] > 0


def test_ingest_file_markdown_and_empty_rejection(client: TestClient) -> None:
    resp = client.post(
        "/ingest/file",
        files={"file": ("arch.md", b"# EKS\nPod Identity uses sts:TagSession.", "text/markdown")},
    )
    assert resp.status_code == 200
    assert resp.json()["filename"] == "arch.md"
    assert resp.json()["chunks_indexed"] == 1

    empty_resp = client.post(
        "/ingest/file",
        files={"file": ("empty.txt", b"   ", "text/plain")},
    )
    assert empty_resp.status_code == 400


def test_ingest_multiple_files_mixed_formats(client: TestClient) -> None:
    resp = client.post(
        "/ingest/files",
        files=[
            ("files", ("vpc.md", b"# VPC\nPrivate subnets use NAT GW.", "text/markdown")),
            ("files", ("notes.txt", b"PrivateLink keeps Bedrock on AWS backbone.", "text/plain")),
        ],
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_files"] == 2
    assert body["total_chunks"] == 2
    assert [r["filename"] for r in body["results"]] == ["vpc.md", "notes.txt"]


def test_agent_query_with_tools_and_session_memory(client: TestClient) -> None:
    client.post(
        "/ingest",
        json={"filename": "eks.md", "content": "EKS Pod Identity enforces ABAC in ai-prod."},
    )

    resp1 = client.post(
        "/agent/query",
        json={"question": "What are the active platform guardrails?", "session_id": "sess-1"},
    )
    assert resp1.status_code == 200
    b1 = resp1.json()
    assert b1["session_id"] == "sess-1"
    assert b1["tool_used"] == "list_platform_guardrails"
    assert b1["steps"] == ["retrieve", "use_tool", "generate"]
    assert "Active Platform Guardrails" in b1["answer"]

    resp2 = client.post(
        "/agent/query",
        json={"question": "Tell me more about EKS Pod Identity", "session_id": "sess-1"},
    )
    assert resp2.status_code == 200
    assert "generate" in resp2.json()["steps"]


def test_chunk_text_edge_cases() -> None:
    assert chunk_text("   ") == []
    with pytest.raises(ValueError):
        chunk_text("hello", chunk_size=50, overlap=50)
