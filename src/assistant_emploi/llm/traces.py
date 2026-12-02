from base64 import b64encode

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from assistant_emploi.llm.reglages import ReglagesLLM


def configurer_traces(reglages: ReglagesLLM) -> TracerProvider | None:
    """Exporte les traces OTel vers Langfuse quand il est configuré ; sinon rien (`None`)."""
    if not (
        reglages.langfuse_host and reglages.langfuse_public_key and reglages.langfuse_secret_key
    ):
        return None
    identifiants = (
        f"{reglages.langfuse_public_key}:{reglages.langfuse_secret_key.get_secret_value()}"
    )
    exporteur = OTLPSpanExporter(
        endpoint=f"{reglages.langfuse_host.rstrip('/')}/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {b64encode(identifiants.encode()).decode()}"},
    )
    traces = TracerProvider(resource=Resource.create({"service.name": "assistant-emploi"}))
    traces.add_span_processor(BatchSpanProcessor(exporteur))
    return traces
