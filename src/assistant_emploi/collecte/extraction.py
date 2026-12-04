"""Extraction des champs d'une Offre depuis un texte collé ou le texte d'une page inconnue.

Elle passe par le Socle LLM, à l'étage `triage`, avec un prompt versionné. Le vocabulaire du
contrat et du télétravail est celui, fermé, de `vocabulaire`.
"""

from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.settings import ModelSettings

from assistant_emploi.collecte.vocabulaire import Contrat, Teletravail
from assistant_emploi.llm import Etage, Prompt, SocleLLM

PROMPT = Path(__file__).parent / "prompts" / "extraction_offre.v2.md"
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


REGLAGES_EXTRACTION = ModelSettings(temperature=0)
"""Température nulle : le même texte donne les mêmes champs."""


class _SortieDuModele(OffreExtraite):
    """Le schéma que voit le modèle : `texte` est obligatoire, sinon un modèle économe l'omet.
    Une chaîne vide dit qu'il n'y a pas d'Offre dans le texte."""

    texte: str = Field(description="Le texte de l'Offre elle-même ; vide s'il n'y a pas d'Offre.")


class ExtractionEchouee(Exception):
    """Le modèle a répondu, mais sa sortie est inutilisable."""


class ExtractionIndisponible(Exception):
    """Le modèle n'a pas pu être appelé : fournisseur injoignable ou LLM non configuré."""


class Extracteur(Protocol):
    """Port : extrait une Offre d'un texte."""

    async def extraire(self, texte: str) -> OffreExtraite: ...


class ExtracteurLLM:
    """Adaptateur du port `Extracteur` sur le Socle LLM (étage `triage`).

    L'appel n'est pas rattaché à une Offre dans le journal des coûts (`offre_id`) : l'Offre n'existe
    pas encore quand on extrait ses champs.
    """

    def __init__(self, socle: SocleLLM, prompt: Prompt | None = None) -> None:
        self._socle = socle
        self._prompt = prompt or Prompt.charger(PROMPT)

    async def extraire(self, texte: str) -> OffreExtraite:
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=_SortieDuModele,
            model_settings=REGLAGES_EXTRACTION,
        )
        try:
            sortie = (await agent.run(texte[:TEXTE_MAX])).output
            return OffreExtraite(**{**sortie.model_dump(), "texte": sortie.texte or None})
        except UnexpectedModelBehavior as erreur:
            raise ExtractionEchouee(f"sortie inutilisable : {erreur}") from erreur
        except ModelAPIError as erreur:
            raise ExtractionIndisponible(f"modèle injoignable : {erreur}") from erreur
