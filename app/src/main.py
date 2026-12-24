"""FastAPI RAG service with Qdrant retrieval, streaming LLM responses, and LLMOps metrics."""

import io
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from pypdf import PdfReader

from src.agent import LangGraphRAGAgent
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


class BatchIngestResponse(BaseModel):
    total_files: int
    total_chunks: int
    results: list[IngestResponse]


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


class AgentQueryRequest(BaseModel):
    """Payload for stateful LangGraph Agentic RAG with tools and session memory."""

    question: str = Field(..., min_length=1)
    session_id: str = Field(default="default-session", min_length=1)


class AgentQueryResponse(QueryResponse):
    steps: list[str]
    tool_used: str | None = None
    session_id: str


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize shared clients once at startup (replaces legacy @app.on_event)."""
    settings: Settings = get_settings()
    app.state.settings = settings
    app.state.vector_store = VectorStore(settings)
    app.state.llm_client = get_llm_client(settings)
    app.state.agent = LangGraphRAGAgent(
        settings=settings,
        vector_store=app.state.vector_store,
        llm_client=app.state.llm_client,
    )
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

    @app.post("/ingest/file", response_model=IngestResponse, tags=["rag"])
    def ingest_file(file: Annotated[UploadFile, File()]) -> IngestResponse:
        """Upload a single .md, .txt, or .pdf file, extract text, chunk, and index into Qdrant."""
        return _ingest_single_upload(app.state.vector_store, file)

    @app.post("/ingest/files", response_model=BatchIngestResponse, tags=["rag"])
    def ingest_files(files: Annotated[list[UploadFile], File()]) -> BatchIngestResponse:
        """Upload multiple .md, .txt, or .pdf files in one batch and index into Qdrant."""
        if not files:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="At least one file is required.",
            )
        results = [_ingest_single_upload(app.state.vector_store, f) for f in files]
        return BatchIngestResponse(
            total_files=len(results),
            total_chunks=sum(r.chunks_indexed for r in results),
            results=results,
        )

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

    @app.post("/agent/query", response_model=AgentQueryResponse, tags=["agent"])
    def agent_query(payload: AgentQueryRequest) -> AgentQueryResponse:
        """Run stateful LangGraph Agentic RAG with query rewriting, tools, and session memory."""
        agent: LangGraphRAGAgent = app.state.agent
        # Ensure agent shares any runtime-swapped vector_store (e.g., in tests)
        agent._vector_store = app.state.vector_store
        result = agent.run(question=payload.question, session_id=payload.session_id)
        return AgentQueryResponse(
            answer=result.answer,
            sources=[SourceRef(**s) for s in result.sources],
            steps=result.steps,
            tool_used=result.tool_used,
            session_id=result.session_id,
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            ttft_seconds=result.ttft_seconds,
            estimated_cost_usd=result.estimated_cost_usd,
        )

    return app


def _ingest_single_upload(vector_store: VectorStore, file: UploadFile) -> IngestResponse:
    """Shared helper to validate, extract, chunk, and upsert one uploaded file."""
    filename = file.filename or "uploaded.txt"
    raw = file.file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"{filename} exceeds 10 MB limit.",
        )

    if filename.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw))
        content = "\n".join(page.extract_text() or "" for page in reader.pages)
    else:
        content = raw.decode("utf-8", errors="ignore")

    chunks = chunk_text(content)
    if not chunks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{filename} produced zero text chunks.",
        )

    tracer = get_tracer()
    doc_id = str(uuid.uuid4())
    with tracer.start_as_current_span("rag.ingest.file") as span:
        count = vector_store.upsert_chunks(doc_id=doc_id, filename=filename, chunks=chunks)
        span.set_attribute("rag.doc_id", doc_id)
        span.set_attribute("rag.filename", filename)
        span.set_attribute("rag.chunks_indexed", count)

    return IngestResponse(doc_id=doc_id, filename=filename, chunks_indexed=count)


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
