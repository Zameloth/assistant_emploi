"""Extraction des champs d'une Offre depuis un texte collé ou le texte d'une page inconnue.

Elle passe par le Socle LLM, à l'étage `triage`, avec un prompt versionné. Le vocabulaire du
contrat et du télétravail est celui, fermé, de `vocabulaire`.
"""

import logging
import re
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.settings import ModelSettings

from assistant_emploi.collecte.vocabulaire import Contrat, Teletravail
from assistant_emploi.llm import Etage, Prompt, SocleLLM

logger = logging.getLogger(__name__)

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


class _SortieDuModele(BaseModel):
    """Le schéma que voit le modèle. Il ne recopie pas le texte de l'Offre (long, coûteux, et il
    le résume) : il donne les mots qui le délimitent, et `decouper` le découpe dans le texte."""

    entreprise: str | None = Field(default=None, description="L'entreprise qui recrute.")
    titre: str | None = Field(default=None, description="L'intitulé du poste.")
    ville: str | None = Field(default=None, description="La ville du poste.")
    contrat: Contrat | None = None
    teletravail: Teletravail | None = None
    debut_texte: str = Field(
        description="Les 8 à 15 premiers mots du corps de l'Offre, recopiés à l'identique ; "
        "vide s'il n'y a pas d'Offre."
    )
    fin_texte: str = Field(
        description="Les 8 à 15 derniers mots du corps de l'Offre, recopiés à l'identique ; "
        "vide s'il n'y a pas d'Offre."
    )


TAILLE_MIN_TEXTE = 100
FRACTION_MIN_TEXTE = 0.1
"""En dessous, la tranche entre les repères est trop courte pour être le corps de l'Offre."""


def _motif(repere: str) -> re.Pattern[str] | None:
    mots = repere.split()
    if not mots:
        return None
    return re.compile(r"\s+".join(re.escape(mot) for mot in mots), re.IGNORECASE)


def _decouper(source: str, debut: str, fin: str) -> tuple[str | None, str]:
    """La tranche et, à défaut, la raison de son absence."""
    motif_debut, motif_fin = _motif(debut), _motif(fin)
    if motif_debut is None or motif_fin is None:
        return None, "repères vides"
    premier = motif_debut.search(source)
    derniers = list(motif_fin.finditer(source))
    if premier is None or not derniers:
        return None, "repères introuvables"
    if derniers[-1].end() <= premier.start():
        return None, "repères inversés"
    tranche = source[premier.start() : derniers[-1].end()]
    if len(tranche) < max(TAILLE_MIN_TEXTE, FRACTION_MIN_TEXTE * len(source)):
        return None, "tranche trop courte"
    return tranche, ""


def decouper(source: str, debut: str, fin: str) -> str | None:
    """Le corps de l'Offre : de `debut` à `fin` dans `source`, repères tolérants à la casse et aux
    espaces. `None` si un repère est vide ou introuvable, s'ils sont inversés ou si la tranche est
    trop courte (moins de `TAILLE_MIN_TEXTE` caractères ou de `FRACTION_MIN_TEXTE` de la source)."""
    return _decouper(source, debut, fin)[0]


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
        source = texte[:TEXTE_MAX]
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=_SortieDuModele,
            model_settings=REGLAGES_EXTRACTION,
            retries=1,
        )

        @agent.output_validator
        def exiger_les_reperes(ctx: RunContext[None], sortie: _SortieDuModele) -> _SortieDuModele:
            """Des champs remplis sans corps délimité sont contradictoires : une seule relance."""
            champs = (sortie.entreprise, sortie.titre, sortie.ville)
            if ctx.retry >= 1 or not any(champs):
                return sortie
            corps, raison = _decouper(source, sortie.debut_texte, sortie.fin_texte)
            if corps is None:
                raise ModelRetry(
                    f"Tu as reconnu une Offre, mais ses repères sont inutilisables ({raison}). "
                    "Rends `debut_texte` et `fin_texte` : mots recopiés à l'identique depuis une "
                    "seule ligne du texte (sans enjamber un saut de ligne), début et fin du corps "
                    "entier de l'Offre : de l'intitulé du poste à la dernière ligne de profil ou "
                    "de conditions."
                )
            return sortie

        try:
            sortie = (await agent.run(source)).output
        except UnexpectedModelBehavior as erreur:
            raise ExtractionEchouee(f"sortie inutilisable : {erreur}") from erreur
        except ModelAPIError as erreur:
            raise ExtractionIndisponible(f"modèle injoignable : {erreur}") from erreur
        corps, raison = _decouper(source, sortie.debut_texte, sortie.fin_texte)
        if corps is None:  # les repères sont des mots de l'Offre : ni eux ni le texte au journal
            logger.warning(
                "Corps de l'Offre non délimité : %s (%d et %d mots)",
                raison,
                len(sortie.debut_texte.split()),
                len(sortie.fin_texte.split()),
            )
        return OffreExtraite(**sortie.model_dump(exclude={"debut_texte", "fin_texte"}), texte=corps)
