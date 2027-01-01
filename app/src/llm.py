"""Pluggable LLM streaming clients: Amazon Bedrock (prod) and Mock (₹0 local/CI)."""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

import boto3
import httpx

from src.config import Settings


@dataclass(frozen=True)
class StreamEvent:
    """Uniform event yielded by every LLM adapter so routes stay provider-agnostic."""

    text_delta: str = ""
    is_final: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    ttft_seconds: float = 0.0
    model_id: str = ""


class LLMClient(Protocol):
    """Contract that both MockLLMClient and BedrockLLMClient implement."""

    def stream_answer(self, question: str, contexts: list[str]) -> Iterator[StreamEvent]:
        """Yield text chunks first, then one final StreamEvent with usage + TTFT."""
        ...


def build_rag_prompt(question: str, contexts: list[str]) -> str:
    """Combine retrieved Qdrant chunks with the user question (grounded RAG prompt)."""
    if not contexts:
        return (
            "No matching documents were found in the knowledge base. "
            f"Answer briefly and state that no internal context matched.\n\nQuestion: {question}"
        )

    joined_context = "\n\n---\n\n".join(contexts)
    return (
        "You are a helpful internal engineering assistant. "
        "Answer ONLY using the provided context. If the answer is missing, say so.\n\n"
        f"Context:\n{joined_context}\n\n"
        f"Question: {question}"
    )


class MockLLMClient:
    """Strict ₹0 local adapter that simulates token-by-token streaming and TTFT."""

    model_id = "mock-llm-v1"

    def stream_answer(self, question: str, contexts: list[str]) -> Iterator[StreamEvent]:
        start = time.perf_counter()
        prompt = build_rag_prompt(question, contexts)
        input_tokens = max(1, len(prompt.split()))

        if contexts:
            reply = (
                f"[Mock Bedrock Answer] Based on {len(contexts)} retrieved chunk(s): "
                f"{contexts[0][:180].strip()}..."
            )
        else:
            reply = "[Mock Bedrock Answer] No ingested documents matched your query yet."

        words = reply.split(" ")
        ttft: float | None = None

        for idx, word in enumerate(words):
            time.sleep(0.02)  # Simulate network/token generation delay for realistic TTFT
            delta = word if idx == 0 else f" {word}"
            if ttft is None:
                ttft = time.perf_counter() - start
            yield StreamEvent(text_delta=delta, model_id=self.model_id)

        yield StreamEvent(
            is_final=True,
            input_tokens=input_tokens,
            output_tokens=len(words),
            ttft_seconds=ttft or (time.perf_counter() - start),
            model_id=self.model_id,
        )


class BedrockLLMClient:
    """Production Amazon Bedrock client using the unified ConverseStream API."""

    def __init__(self, settings: Settings) -> None:
        # No static keys passed! boto3 automatically reads short-lived creds
        # injected by eks-pod-identity-agent (with ABAC eks-namespace tags).
        self._client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        self._model_id = settings.bedrock_model_id
        self._max_tokens = settings.bedrock_max_tokens

    def stream_answer(self, question: str, contexts: list[str]) -> Iterator[StreamEvent]:
        start = time.perf_counter()
        prompt = build_rag_prompt(question, contexts)

        response = self._client.converse_stream(
            modelId=self._model_id,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": self._max_tokens, "temperature": 0.2},
        )

        ttft: float | None = None
        input_tokens = 0
        output_tokens = 0

        for event in response["stream"]:
            if "contentBlockDelta" in event:
                text = event["contentBlockDelta"].get("delta", {}).get("text", "")
                if text:
                    if ttft is None:
                        ttft = time.perf_counter() - start
                    yield StreamEvent(text_delta=text, model_id=self._model_id)

            elif "metadata" in event:
                usage = event["metadata"].get("usage", {})
                input_tokens = int(usage.get("inputTokens", 0))
                output_tokens = int(usage.get("outputTokens", 0))

        yield StreamEvent(
            is_final=True,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            ttft_seconds=ttft or (time.perf_counter() - start),
            model_id=self._model_id,
        )


class GatewayLLMClient:
    """OpenAI-compatible streaming client routing through the LiteLLM AI Gateway."""

    def __init__(self, settings: Settings) -> None:
        self._url = f"{settings.gateway_url.rstrip('/')}/v1/chat/completions"
        self._model = settings.gateway_model
        self._api_key = settings.gateway_api_key
        self._max_tokens = settings.bedrock_max_tokens

    def stream_answer(self, question: str, contexts: list[str]) -> Iterator[StreamEvent]:
        start = time.perf_counter()
        prompt = build_rag_prompt(question, contexts)
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": self._max_tokens,
            "temperature": 0.2,
            "stream": True,
            "stream_options": {"include_usage": True},
        }

        ttft: float | None = None
        input_tokens = max(1, len(prompt.split()))
        output_tokens = 0
        collected: list[str] = []

        with httpx.stream("POST", self._url, json=payload, headers=headers, timeout=60.0) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line.startswith("data: "):
                    continue
                data_str = line.removeprefix("data: ").strip()
                if data_str == "[DONE]":
                    break
                chunk = json.loads(data_str)

                usage = chunk.get("usage") or {}
                if usage:
                    input_tokens = int(usage.get("prompt_tokens", input_tokens))
                    output_tokens = int(usage.get("completion_tokens", output_tokens))

                choices = chunk.get("choices") or []
                if choices:
                    delta = choices[0].get("delta", {}).get("content") or ""
                    if delta:
                        if ttft is None:
                            ttft = time.perf_counter() - start
                        output_tokens += 1
                        collected.append(delta)
                        yield StreamEvent(text_delta=delta, model_id=self._model)

        # When LiteLLM runs in offline mock_response mode, append a concise summary
        # of the top Qdrant chunks so the UI still displays grounded document context.
        full_text = "".join(collected)
        if "[LiteLLM Gateway]" in full_text and contexts:
            excerpts = "\n".join(f"• {c[:220].strip()}..." for c in contexts[:2])
            summary = f"\n\nGrounded Context Summary:\n{excerpts}"
            yield StreamEvent(text_delta=summary, model_id=self._model)

        yield StreamEvent(
            is_final=True,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            ttft_seconds=ttft or (time.perf_counter() - start),
            model_id=self._model,
        )


def get_llm_client(settings: Settings) -> LLMClient:
    """Factory returning the configured LLM adapter."""
    if settings.llm_provider == "bedrock":
        return BedrockLLMClient(settings)
    if settings.llm_provider == "gateway":
        return GatewayLLMClient(settings)
    return MockLLMClient()
