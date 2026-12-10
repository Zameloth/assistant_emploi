"""Traces OTel des agents, exportées vers Langfuse quand il est configuré.

Un seul `TracerProvider` par processus : `traces_du_processus` l'installe pour tous les agents
PydanticAI au démarrage (lifespan web, lancement du worker) et le vide à l'arrêt, sans quoi
les spans d'un processus court seraient perdus.
"""

import json
from base64 import b64encode
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import INVALID_SPAN, Span
from opentelemetry.util.types import AttributeValue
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
    traces.add_span_processor(_PropagateurDAttributs())
    traces.add_span_processor(BatchSpanProcessor(exporteur))
    return traces


_ATTRIBUTS_PROPAGES = "assistant_emploi.attributs_propages"
"""Clé du contexte OTel des attributs que `propager_attributs` pose sur les descendants."""


class _PropagateurDAttributs(SpanProcessor):
    """Copie sur chaque span qui démarre les attributs propagés par son contexte parent."""

    def on_start(self, span, parent_context=None) -> None:  # type: ignore[no-untyped-def]
        attributs = otel_context.get_value(_ATTRIBUTS_PROPAGES, parent_context)
        if attributs:
            span.set_attributes(attributs)  # type: ignore[arg-type]


@contextmanager
def propager_attributs(span: Span, attributs: Mapping[str, AttributeValue]) -> Iterator[None]:
    """Pose ces attributs sur `span` et sur tous les spans démarrés dans le bloc. Langfuse v4
    range les observations dans une table à plat : les attributs de trace (session, tags,
    métadonnées) et d'expérience qu'elle filtre doivent figurer sur chaque observation, pas
    seulement sur la racine. Sans traces exportées, le span est invalide et rien n'est posé."""
    span.set_attributes(attributs)
    deja = otel_context.get_value(_ATTRIBUTS_PROPAGES) or {}
    propages = {**deja, **attributs}
    jeton = otel_context.attach(otel_context.set_value(_ATTRIBUTS_PROPAGES, propages))
    try:
        yield
    finally:
        otel_context.detach(jeton)


_traces_courantes: TracerProvider | None = None
"""Le `TracerProvider` installé par `traces_du_processus`, s'il y en a un."""


@contextmanager
def traces_du_processus(
    reglages: Settings, exporteur: SpanExporter | None = None
) -> Iterator[TracerProvider | None]:
    """Instrumente tous les agents pendant la vie du processus, puis vide et ferme l'export.
    Imbriqué, il rend à la sortie les traces englobantes."""
    global _traces_courantes
    traces = configurer_traces(reglages, exporteur)
    if traces is None:
        yield None
        return
    precedentes = _traces_courantes
    Agent.instrument_all(InstrumentationSettings(tracer_provider=traces))
    _traces_courantes = traces
    try:
        yield traces
    finally:
        _traces_courantes = precedentes
        Agent.instrument_all(
            InstrumentationSettings(tracer_provider=precedentes) if precedentes else False
        )
        traces.force_flush()
        traces.shutdown()


@contextmanager
def span_de_tache(nom: str) -> Iterator[Span]:
    """Un span racine qui regroupe dans une même trace les runs d'agent d'une tâche, et sur
    lequel la tâche pose ses propres résultats (`langfuse.trace.metadata.*`). Sans traces
    exportées, le span ne fait rien et son identifiant de trace est invalide."""
    if _traces_courantes is None:
        yield INVALID_SPAN
        return
    with _traces_courantes.get_tracer("assistant_emploi").start_as_current_span(nom) as span:
        yield span


def identifiant_de_trace(span: Span) -> str | None:
    """L'identifiant de trace d'un span (32 chiffres hexadécimaux), `None` s'il est invalide."""
    contexte = span.get_span_context()
    return format(contexte.trace_id, "032x") if contexte.is_valid else None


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
        **({"effort": appel.effort} if appel.effort else {}),
    }.items():
        span.set_attribute(f"langfuse.observation.metadata.{cle}", valeur)
        span.set_attribute(f"langfuse.trace.metadata.{cle}", valeur)


def annoter_cout(cout: Decimal) -> None:
    """Pose sur la génération courante le coût rendu par OpenRouter. Langfuse ne connaît pas le
    prix des modèles servis par OpenRouter (hébergeur, cache, raisonnement) : sans coût fourni, il
    affiche 0. Attribut lu par l'ingestion OTel de Langfuse 4.91 (objet JSON, clé `total`)."""
    trace.get_current_span().set_attribute(
        "langfuse.observation.cost_details", json.dumps({"total": float(cout)})
    )


def annoter_effort_inconnu() -> None:
    """Remplace l'effort du span courant : la réponse rejouée n'a pas d'effort enregistré."""
    span = trace.get_current_span()
    for portee in ("observation", "trace"):
        span.set_attribute(f"langfuse.{portee}.metadata.effort", "inconnu")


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
