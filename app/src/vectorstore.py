"""Qdrant vector store wrapper and deterministic/Bedrock embedding helpers."""

import hashlib
import json
import math
import uuid
from dataclasses import dataclass

import boto3
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from src.config import Settings


@dataclass(frozen=True)
class RetrievedChunk:
    """Single search hit returned from Qdrant with its source metadata."""

    text: str
    filename: str
    chunk_index: int
    score: float


def chunk_text(text: str, chunk_size: int = 400, overlap: int = 60) -> list[str]:
    """Split text into overlapping character windows so context isn't cut mid-sentence."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if chunk_size <= overlap:
        raise ValueError("chunk_size must be greater than overlap")

    chunks: list[str] = []
    step = chunk_size - overlap
    for start in range(0, len(cleaned), step):
        piece = cleaned[start : start + chunk_size].strip()
        if piece:
            chunks.append(piece)
        if start + chunk_size >= len(cleaned):
            break
    return chunks


def _mock_embed(text: str, dim: int) -> list[float]:
    """Deterministic unit-normalized bag-of-words hash embedding (₹0, offline)."""
    vec = [0.0] * dim
    tokens = text.lower().split()
    if not tokens:
        return vec

    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class VectorStore:
    """Thin wrapper around QdrantClient for ingesting and retrieving RAG chunks."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = QdrantClient(url=settings.qdrant_url, timeout=5.0)
        self._collection = settings.qdrant_collection
        self._bedrock = (
            boto3.client("bedrock-runtime", region_name=settings.aws_region)
            if settings.llm_provider == "bedrock"
            else None
        )

    def _vector_dim(self) -> int:
        # Titan Embed v2 defaults to 1024 dims; mock mode uses compact 64 dims
        return 1024 if self._settings.llm_provider == "bedrock" else self._settings.embedding_dim

    def _embed(self, text: str) -> list[float]:
        if self._bedrock is None:
            return _mock_embed(text, self._settings.embedding_dim)

        body = json.dumps({"inputText": text, "dimensions": 1024, "normalize": True})
        resp = self._bedrock.invoke_model(
            modelId="amazon.titan-embed-text-v2:0",
            body=body,
            contentType="application/json",
            accept="application/json",
        )
        payload = json.loads(resp["body"].read())
        return payload["embedding"]

    def ensure_collection(self) -> None:
        """Idempotently create the Qdrant collection if it does not exist yet."""
        existing = {c.name for c in self._client.get_collections().collections}
        if self._collection not in existing:
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=VectorParams(size=self._vector_dim(), distance=Distance.COSINE),
            )

    def upsert_chunks(self, doc_id: str, filename: str, chunks: list[str]) -> int:
        """Embed and store document chunks in Qdrant; returns number of points stored."""
        if not chunks:
            return 0
        self.ensure_collection()

        points = [
            PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{doc_id}:{idx}")),
                vector=self._embed(chunk),
                payload={
                    "doc_id": doc_id,
                    "filename": filename,
                    "chunk_index": idx,
                    "text": chunk,
                },
            )
            for idx, chunk in enumerate(chunks)
        ]
        self._client.upsert(collection_name=self._collection, points=points)
        return len(points)

    def search(self, query: str, top_k: int = 3) -> list[RetrievedChunk]:
        """Return top_k most relevant chunks using cosine similarity."""
        self.ensure_collection()
        result = self._client.query_points(
            collection_name=self._collection,
            query=self._embed(query),
            limit=top_k,
            with_payload=True,
        )
        hits: list[RetrievedChunk] = []
        for pt in result.points:
            payload = pt.payload or {}
            hits.append(
                RetrievedChunk(
                    text=str(payload.get("text", "")),
                    filename=str(payload.get("filename", "unknown")),
                    chunk_index=int(payload.get("chunk_index", 0)),
                    score=float(pt.score),
                )
            )
        return hits

    def is_healthy(self) -> bool:
        """Used by /readyz to confirm Qdrant is reachable."""
        try:
            self._client.get_collections()
            return True
        except Exception:
            return False
