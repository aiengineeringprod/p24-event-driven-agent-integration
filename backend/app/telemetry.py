"""OpenTelemetry spans for relay and consumer stages, plus Prometheus counters for outcomes."""

import os
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import Counter

SERVICE = "p24-event-driven-agent-integration"
tracer = trace.get_tracer(SERVICE, "1.0.0")

deliveries = Counter("p24_deliveries", "Consumer outcomes per delivery attempt", ["outcome"])
relayed = Counter("p24_relayed_events", "Outbox rows relayed to the broker")
pipeline_ticks = Counter("p24_pipeline_ticks", "Relay and consume passes", ["trigger"])


@contextmanager
def stage_span(stage: str, **attributes: str):
    """Span for one pipeline stage. Attributes are identifiers only, never payload content."""
    with tracer.start_as_current_span(f"pipeline.{stage}") as span:
        span.set_attribute("p24.stage", stage)
        for key, value in attributes.items():
            span.set_attribute(f"p24.{key}", value)
        yield span


_provider: TracerProvider | None = None


def configure_tracing() -> TracerProvider:
    """Install the tracer provider once per process. Repeated app creation reuses it."""
    global _provider
    if _provider is not None:
        return _provider
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
    trace.set_tracer_provider(provider)
    _provider = provider
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
        )
    return provider
