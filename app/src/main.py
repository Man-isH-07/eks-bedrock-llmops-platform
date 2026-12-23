"""FastAPI RAG service with Qdrant retrieval, streaming LLM responses, and LLMOps metrics."""

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from src.config import Settings, get_settings
from src.llm import LLMClient, get_llm_client
from src.metrics import record_llm_usage
from src.telemetry import get_tracer, setup_telemetry
from src.vectorstore import RetrievedChunk, VectorStore, chunk_text


class IngestRequest(BaseModel):
    """Payload for ingesting a document into Qdrant."""

    filename: str = Field(..., min_length=1, examples=["eks-runbook.md"])
    content: str = Field(..., min_length=1)
    doc_id: str | None = None


class IngestResponse(BaseModel):
    doc_id: str
    filename: str
    chunks_indexed: int


class QueryRequest(BaseModel):
    """Payload for asking a question against ingested knowledge-base documents."""

    question: str = Field(..., min_length=1)
    top_k: int = Field(default=3, ge=1, le=10)
    stream: bool = True


class SourceRef(BaseModel):
    filename: str
    chunk_index: int
    score: float


class QueryResponse(BaseModel):
    answer: str
    sources: list[SourceRef]
    model: str
    input_tokens: int
    output_tokens: int
    ttft_seconds: float
    estimated_cost_usd: float


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize shared clients once at startup (replaces legacy @app.on_event)."""
    settings: Settings = get_settings()
    app.state.settings = settings
    app.state.vector_store = VectorStore(settings)
    app.state.llm_client = get_llm_client(settings)
    yield


def create_app() -> FastAPI:
    """App factory — makes testing with mocked dependencies clean and predictable."""
    settings = get_settings()
    app = FastAPI(
        title="Zero-Trust GenAI & RAG Platform API",
        version="0.1.0",
        lifespan=lifespan,
    )
    setup_telemetry(app, settings)

    ui_path = Path(__file__).parent / "static" / "index.html"

    @app.get("/", include_in_schema=False)
    def ui() -> FileResponse:
        """Serve the lightweight Gemini-style Chat & Ingest UI."""
        return FileResponse(ui_path)

    @app.get("/healthz", tags=["probes"])
    def healthz() -> dict[str, str]:
        """Liveness probe: confirms Python process is alive (never checks external DB)."""
        return {"status": "ok"}

    @app.get("/readyz", tags=["probes"])
    def readyz(response: Response) -> dict[str, str]:
        """Readiness probe: confirms Qdrant is reachable before receiving traffic."""
        vector_store: VectorStore = app.state.vector_store
        if not vector_store.is_healthy():
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "reason": "qdrant_unreachable"}
        return {"status": "ready"}

    @app.get("/metrics", tags=["observability"])
    def metrics() -> Response:
        """Prometheus scrape endpoint exposing token, TTFT, and USD cost metrics."""
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/ingest", response_model=IngestResponse, tags=["rag"])
    def ingest(payload: IngestRequest) -> IngestResponse:
        """Chunk document text and upsert embeddings into Qdrant."""
        tracer = get_tracer()
        vector_store: VectorStore = app.state.vector_store
        doc_id = payload.doc_id or str(uuid.uuid4())

        with tracer.start_as_current_span("rag.ingest") as span:
            chunks = chunk_text(payload.content)
            if not chunks:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Document content produced zero chunks.",
                )
            count = vector_store.upsert_chunks(
                doc_id=doc_id,
                filename=payload.filename,
                chunks=chunks,
            )
            span.set_attribute("rag.doc_id", doc_id)
            span.set_attribute("rag.chunks_indexed", count)

        return IngestResponse(doc_id=doc_id, filename=payload.filename, chunks_indexed=count)

    @app.post("/query", tags=["rag"])
    def query(payload: QueryRequest):
        """Retrieve relevant context from Qdrant and stream (or return) the LLM answer."""
        tracer = get_tracer()
        cfg: Settings = app.state.settings
        vector_store: VectorStore = app.state.vector_store
        llm_client: LLMClient = app.state.llm_client

        with tracer.start_as_current_span("rag.retrieve") as span:
            hits: list[RetrievedChunk] = vector_store.search(payload.question, top_k=payload.top_k)
            span.set_attribute("rag.hits", len(hits))

        contexts = [h.text for h in hits]
        sources = [
            SourceRef(filename=h.filename, chunk_index=h.chunk_index, score=round(h.score, 4))
            for h in hits
        ]

        if not payload.stream:
            return _run_non_streaming(
                question=payload.question,
                contexts=contexts,
                sources=sources,
                cfg=cfg,
                llm_client=llm_client,
            )

        return StreamingResponse(
            _stream_sse(
                question=payload.question,
                contexts=contexts,
                sources=sources,
                cfg=cfg,
                llm_client=llm_client,
            ),
            media_type="text/event-stream",
        )

    return app


def _run_non_streaming(
    *,
    question: str,
    contexts: list[str],
    sources: list[SourceRef],
    cfg: Settings,
    llm_client: LLMClient,
) -> QueryResponse:
    tracer = get_tracer()
    parts: list[str] = []
    final_usage = {"input_tokens": 0, "output_tokens": 0, "ttft": 0.0, "model": ""}

    with tracer.start_as_current_span("llm.generate"):
        for event in llm_client.stream_answer(question, contexts):
            if event.text_delta:
                parts.append(event.text_delta)
            if event.is_final:
                final_usage = {
                    "input_tokens": event.input_tokens,
                    "output_tokens": event.output_tokens,
                    "ttft": event.ttft_seconds,
                    "model": event.model_id,
                }

    cost_usd = record_llm_usage(
        namespace=cfg.pod_namespace,
        model=final_usage["model"],
        provider=cfg.llm_provider,
        input_tokens=final_usage["input_tokens"],
        output_tokens=final_usage["output_tokens"],
        ttft_seconds=final_usage["ttft"],
    )

    return QueryResponse(
        answer="".join(parts),
        sources=sources,
        model=final_usage["model"],
        input_tokens=final_usage["input_tokens"],
        output_tokens=final_usage["output_tokens"],
        ttft_seconds=round(final_usage["ttft"], 4),
        estimated_cost_usd=cost_usd,
    )


def _stream_sse(
    *,
    question: str,
    contexts: list[str],
    sources: list[SourceRef],
    cfg: Settings,
    llm_client: LLMClient,
) -> Iterator[str]:
    tracer = get_tracer()
    sources_payload = {"type": "sources", "sources": [s.model_dump() for s in sources]}
    yield f"data: {json.dumps(sources_payload)}\n\n"

    # Use start_span + finally instead of start_as_current_span because FastAPI
    # iterates sync generators across AnyIO worker threads (avoids ContextVar detach errors).
    span = tracer.start_span("llm.stream")
    try:
        for event in llm_client.stream_answer(question, contexts):
            if event.text_delta:
                yield f"data: {json.dumps({'type': 'delta', 'text': event.text_delta})}\n\n"

            if event.is_final:
                cost_usd = record_llm_usage(
                    namespace=cfg.pod_namespace,
                    model=event.model_id,
                    provider=cfg.llm_provider,
                    input_tokens=event.input_tokens,
                    output_tokens=event.output_tokens,
                    ttft_seconds=event.ttft_seconds,
                )
                span.set_attribute("llm.model", event.model_id)
                span.set_attribute("llm.input_tokens", event.input_tokens)
                span.set_attribute("llm.output_tokens", event.output_tokens)
                span.set_attribute("llm.cost_usd", cost_usd)

                done_payload = {
                    "type": "done",
                    "model": event.model_id,
                    "input_tokens": event.input_tokens,
                    "output_tokens": event.output_tokens,
                    "ttft_seconds": round(event.ttft_seconds, 4),
                    "estimated_cost_usd": cost_usd,
                }
                yield f"data: {json.dumps(done_payload)}\n\n"
    finally:
        span.end()


app = create_app()
