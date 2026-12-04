"""Extraction des champs d'une Offre depuis un texte collé ou le texte d'une page inconnue.

Elle passe par le Socle LLM, à l'étage `triage`, avec un prompt versionné. Le vocabulaire du
contrat et du télétravail est celui, fermé, de `vocabulaire`.
"""

from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelHTTPError, UnexpectedModelBehavior

from assistant_emploi.collecte.vocabulaire import Contrat, Teletravail
from assistant_emploi.llm import Etage, Prompt, SocleLLM

PROMPT = Path(__file__).parent / "prompts" / "extraction_offre.v1.md"
TEXTE_MAX = 30_000
"""Caractères du texte transmis au modèle : une page très longue est tronquée."""


class OffreExtraite(BaseModel):
    """Les champs d'une Offre tels que le texte les donne ; `None` veut dire « introuvable »."""

    entreprise: str | None = Field(default=None, description="L'entreprise qui recrute.")
    titre: str | None = Field(default=None, description="L'intitulé du poste.")
    ville: str | None = Field(default=None, description="La ville du poste.")
    contrat: Contrat | None = None
    teletravail: Teletravail | None = None
    texte: str | None = Field(default=None, description="Le texte de l'Offre elle-même.")


class ExtractionEchouee(Exception):
    """Le modèle n'a pas pu extraire l'Offre (réponse invalide, fournisseur en erreur)."""


class Extracteur(Protocol):
    """Port : extrait une Offre d'un texte."""

    async def extraire(self, texte: str) -> OffreExtraite: ...


class ExtracteurLLM:
    """Adaptateur du port `Extracteur` sur le Socle LLM (étage `triage`)."""

    def __init__(self, socle: SocleLLM, prompt: Prompt | None = None) -> None:
        self._socle = socle
        self._prompt = prompt or Prompt.charger(PROMPT)

    async def extraire(self, texte: str) -> OffreExtraite:
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=OffreExtraite,
            model_settings={"temperature": 0},
        )
        try:
            return (await agent.run(texte[:TEXTE_MAX])).output
        except (UnexpectedModelBehavior, ModelHTTPError) as erreur:
            raise ExtractionEchouee(f"extraction impossible : {erreur}") from erreur
