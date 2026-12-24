"""Application settings loaded from environment variables (12-Factor App)."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration. Values come from env vars or defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Service identity (used in logs, OTel traces, and Prometheus labels)
    service_name: str = "rag-api"
    pod_namespace: str = "ai-prod"
    aws_region: str = "ap-south-1"

    # LLM provider toggle:
    # - "mock"    -> strict ₹0 local testing on kind / pytest (no AWS call)
    # - "bedrock" -> direct Amazon Bedrock streaming via EKS Pod Identity
    # - "gateway" -> LiteLLM AI Gateway proxy (ai-gateway namespace)
    llm_provider: Literal["mock", "bedrock", "gateway"] = "mock"
    bedrock_model_id: str = "anthropic.claude-3-5-sonnet-20240620-v1:0"
    bedrock_max_tokens: int = 512

    # LiteLLM AI Gateway settings (used when llm_provider == "gateway")
    gateway_url: str = "http://litellm.ai-gateway.svc.cluster.local:4000"
    gateway_model: str = "rag-default"
    gateway_api_key: str = ""

    # Optional Langfuse AI-native tracing (no-ops cleanly if keys are empty)
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    # Qdrant vector database (in-cluster service DNS in k8s, localhost locally)
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "rag_docs"
    embedding_dim: int = 64  # Compact deterministic vectors for local mock mode

    # Optional OpenTelemetry collector endpoint (Grafana Alloy OTLP gRPC port)
    otlp_endpoint: str | None = None
    enable_tracing: bool = False


# Estimated USD per 1,000 tokens (used for LLMOps cost observability metrics)
MODEL_PRICING_PER_1K: dict[str, dict[str, float]] = {
    "anthropic.claude-3-5-sonnet-20240620-v1:0": {"input": 0.003, "output": 0.015},
    "amazon.titan-embed-text-v2:0": {"input": 0.00002, "output": 0.0},
    # Mirrors Sonnet so dashboards show realistic spend
    "mock-llm-v1": {"input": 0.003, "output": 0.015},
}


@lru_cache
def get_settings() -> Settings:
    """Parse env vars once and cache the Settings object for the process lifetime."""
    return Settings()
