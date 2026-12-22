"""Custom Prometheus LLMOps metrics for token usage, TTFT, and estimated cost."""

from prometheus_client import Counter, Histogram

from src.config import MODEL_PRICING_PER_1K

# Counters ONLY go up — Prometheus calculates rates/totals over time using rate() / increase()
LLM_INPUT_TOKENS_TOTAL = Counter(
    "llm_input_tokens_total",
    "Total input (prompt) tokens sent to the LLM.",
    labelnames=("namespace", "model", "provider"),
)

LLM_OUTPUT_TOKENS_TOTAL = Counter(
    "llm_output_tokens_total",
    "Total output (generated) tokens received from the LLM.",
    labelnames=("namespace", "model", "provider"),
)

LLM_ESTIMATED_COST_USD = Counter(
    "llm_estimated_cost_usd",
    "Cumulative estimated USD cost of LLM requests.",
    labelnames=("namespace", "model", "provider"),
)

# Histogram groups request durations into buckets so Grafana can compute p50 / p95 / p99
LLM_TTFT_SECONDS = Histogram(
    "llm_ttft_seconds",
    "Time-To-First-Token (TTFT) in seconds for streaming LLM responses.",
    labelnames=("namespace", "model", "provider"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0),
)


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Calculate estimated dollar cost for a single LLM call using per-1K pricing."""
    pricing = MODEL_PRICING_PER_1K.get(model, {"input": 0.003, "output": 0.015})
    input_cost = (input_tokens / 1000.0) * pricing["input"]
    output_cost = (output_tokens / 1000.0) * pricing["output"]
    return round(input_cost + output_cost, 8)


def record_llm_usage(
    *,
    namespace: str,
    model: str,
    provider: str,
    input_tokens: int,
    output_tokens: int,
    ttft_seconds: float,
) -> float:
    """Update all LLMOps Prometheus metrics for one completed query and return cost USD."""
    cost_usd = estimate_cost_usd(model, input_tokens, output_tokens)

    labels = {"namespace": namespace, "model": model, "provider": provider}
    LLM_INPUT_TOKENS_TOTAL.labels(**labels).inc(input_tokens)
    LLM_OUTPUT_TOKENS_TOTAL.labels(**labels).inc(output_tokens)
    LLM_ESTIMATED_COST_USD.labels(**labels).inc(cost_usd)
    LLM_TTFT_SECONDS.labels(**labels).observe(ttft_seconds)

    return cost_usd
