from enum import StrEnum
from typing import Protocol

from pydantic_ai.models import Model

from assistant_emploi.llm.prompts import Prompt


class Etage(StrEnum):
    """Étage de modèles : `triage` bon marché, `redaction` fort."""

    TRIAGE = "triage"
    REDACTION = "redaction"


class SourceModeles(Protocol):
    """Port `LLM` : fournit le modèle PydanticAI d'un étage pour une tâche (un prompt).

    Adaptateurs : `OpenRouter` (réel), `Cassettes` (rejeu et enregistrement), faux en test.
    """

    def modele(self, etage: Etage, prompt: Prompt) -> Model: ...
