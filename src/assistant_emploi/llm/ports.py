from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from pydantic_ai.models import Model

from assistant_emploi.llm.prompts import Prompt


class Etage(StrEnum):
    """Étage de modèles : `triage` bon marché, `redaction` fort."""

    TRIAGE = "triage"
    REDACTION = "redaction"


Effort = Literal["low", "medium", "high"]
"""Effort de raisonnement demandé au modèle d'un étage (réglage `LLM_EFFORT_*`)."""


@dataclass(frozen=True)
class Appel:
    """Ce qui identifie un appel LLM partout où il est tracé : journal des coûts, traces,
    cassettes. La tâche est le nom du prompt."""

    tache: str
    version_prompt: str
    etage: Etage
    modele: str
    effort: str | None = None
    """Effort de raisonnement demandé ; vide quand le modèle garde son défaut."""


class SourceModeles(Protocol):
    """Port `SourceModeles` : fournit le modèle PydanticAI d'un étage pour une tâche.

    Adaptateurs : `OpenRouter` (réel), `Cassettes` (rejeu et enregistrement), faux en test.

    Le `prompt` ne sert pas à choisir le modèle, qui ne dépend que de l'étage : il est passé
    pour les cassettes, qui rangent leurs fichiers par tâche et nomment le prompt (et sa
    version) dans l'erreur d'un cache miss.
    """

    def modele(self, etage: Etage, prompt: Prompt) -> Model: ...
