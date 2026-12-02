"""Traces OTel des agents, exportées vers Langfuse quand il est configuré.

Un seul `TracerProvider` par processus : `traces_du_processus` l'installe pour tous les agents
PydanticAI au démarrage (lifespan web, lancement du worker) et le vide à l'arrêt, sans quoi
les spans d'un processus court seraient perdus.
"""

from base64 import b64encode
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from pydantic_ai import Agent
from pydantic_ai.models.instrumented import InstrumentationSettings

from assistant_emploi.config import Settings
from assistant_emploi.llm.ports import Appel


def configurer_traces(
    reglages: Settings, exporteur: SpanExporter | None = None
) -> TracerProvider | None:
    """Le `TracerProvider` qui exporte vers Langfuse (ou vers `exporteur`), ou `None` sans
    Langfuse configuré : aucune trace n'est alors produite."""
    exporteur = exporteur or _exporteur_langfuse(reglages)
    if exporteur is None:
        return None
    traces = TracerProvider(resource=Resource.create({"service.name": "assistant-emploi"}))
    traces.add_span_processor(BatchSpanProcessor(exporteur))
    return traces


@contextmanager
def traces_du_processus(
    reglages: Settings, exporteur: SpanExporter | None = None
) -> Iterator[TracerProvider | None]:
    """Instrumente tous les agents pendant la vie du processus, puis vide et ferme l'export."""
    traces = configurer_traces(reglages, exporteur)
    if traces is None:
        yield None
        return
    Agent.instrument_all(InstrumentationSettings(tracer_provider=traces))
    try:
        yield traces
    finally:
        Agent.instrument_all(False)
        traces.force_flush()
        traces.shutdown()


def annoter_span_courant(appel: Appel) -> None:
    """Pose sur le span courant les attributs que Langfuse lit (intégration OpenTelemetry) :
    la version du prompt en `langfuse.version`, et l'appel en métadonnées d'observation et de
    trace, filtrables."""
    span = trace.get_current_span()
    span.set_attribute("langfuse.version", appel.version_prompt)
    for cle, valeur in {
        "tache": appel.tache,
        "version_prompt": appel.version_prompt,
        "etage": str(appel.etage),
        "modele": appel.modele,
    }.items():
        span.set_attribute(f"langfuse.observation.metadata.{cle}", valeur)
        span.set_attribute(f"langfuse.trace.metadata.{cle}", valeur)


def _exporteur_langfuse(reglages: Settings) -> SpanExporter | None:
    if not (
        reglages.langfuse_host and reglages.langfuse_public_key and reglages.langfuse_secret_key
    ):
        return None
    identifiants = (
        f"{reglages.langfuse_public_key}:{reglages.langfuse_secret_key.get_secret_value()}"
    )
    return OTLPSpanExporter(
        endpoint=f"{reglages.langfuse_host.rstrip('/')}/api/public/otel/v1/traces",
        headers={
            "Authorization": f"Basic {b64encode(identifiants.encode()).decode()}",
            # Sans cet en-tête, Langfuse peut différer l'ingestion OTel jusqu'à 10 minutes.
            "x-langfuse-ingestion-version": "4",
        },
    )
