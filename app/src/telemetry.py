"""OpenTelemetry tracing setup sending OTLP spans to Grafana Alloy / Tempo."""

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from src.config import Settings


def setup_telemetry(app: FastAPI, settings: Settings) -> None:
    """Configure OTel TracerProvider and instrument FastAPI when tracing is enabled."""
    if not (settings.enable_tracing and settings.otlp_endpoint):
        return

    resource = Resource.create(
        {
            "service.name": settings.service_name,
            "service.namespace": settings.pod_namespace,
        }
    )
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=settings.otlp_endpoint, insecure=True)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    FastAPIInstrumentor.instrument_app(app)


def get_tracer() -> trace.Tracer:
    """Return a tracer for creating custom child spans (e.g., rag.retrieve, llm.stream)."""
    return trace.get_tracer("rag-api")
