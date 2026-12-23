"""Extraction des champs d'une Offre depuis un texte collé ou le texte d'une page inconnue.

Elle passe par le Socle LLM, à l'étage `triage`, avec un prompt versionné. Le vocabulaire du
contrat et du télétravail est celui, fermé, de `vocabulaire`.
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.settings import ModelSettings

from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat, Teletravail
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.balises import baliser
from assistant_emploi.llm.pseudonymes import page_capturee
from assistant_emploi.texte import sans_accents_minuscules

logger = logging.getLogger(__name__)

PROMPT = Path(__file__).parent / "prompts" / "extraction_offre.v3.md"
TEXTE_MAX = 30_000
"""Caractères du texte transmis au modèle : une page très longue est tronquée."""


@dataclass(frozen=True)
class IndicesPage:
    """Ce que la page dit de l'Offre visée, hors de son texte : titre, `<h1>` (quand il est
    unique) et méta. Les cartes d'autres Offres d'un portail ne sont pas l'Offre visée."""

    titre_page: str | None = None
    h1: str | None = None
    description: str | None = None
    og_title: str | None = None

    def entete(self) -> str:
        lignes = [
            f"{nom} : {valeur}"
            for nom, valeur in (
                ("Titre de la page", self.titre_page),
                ("Titre principal (h1)", self.h1),
                ("Description", self.description),
                ("og:title", self.og_title),
            )
            if valeur
        ]
        return "\n".join(lignes)


class OffreExtraite(BaseModel):
    """Les champs d'une Offre tels que le texte les donne ; `None` veut dire « introuvable »."""

    entreprise: str | None = Field(default=None, description="L'entreprise qui recrute.")
    titre: str | None = Field(default=None, description="L'intitulé du poste.")
    ville: str | None = Field(default=None, description="La ville du poste.")
    contrat: Contrat | None = None
    teletravail: Teletravail | None = None
    texte: str | None = Field(default=None, description="Le texte de l'Offre elle-même.")

    @property
    def champs(self) -> ChampsCollectes:
        return ChampsCollectes(self.contrat, self.teletravail)


REGLAGES_EXTRACTION = ModelSettings(temperature=0)
"""Température nulle : le même texte donne les mêmes champs."""


class _SortieDuModele(BaseModel):
    """Le schéma que voit le modèle. Il ne recopie pas le texte de l'Offre (long, coûteux, et il
    le résume) : il donne les numéros de ligne qui le délimitent, et le code reprend ces lignes."""

    entreprise: str | None = Field(default=None, description="L'entreprise qui recrute.")
    titre: str | None = Field(default=None, description="L'intitulé du poste.")
    ville: str | None = Field(default=None, description="La ville du poste.")
    contrat: Contrat | None = None
    teletravail: Teletravail | None = None
    ligne_debut: int = Field(
        description="Le numéro de la première ligne de l'Offre ; 0 s'il n'y a pas d'Offre."
    )
    ligne_fin: int = Field(
        description="Le numéro de la dernière ligne de l'Offre ; 0 s'il n'y a pas d'Offre."
    )


TAILLE_MIN_TEXTE = 200
"""En dessous, la tranche entre les lignes est trop courte pour être le corps de l'Offre."""


def _lignes(texte: str) -> list[str]:
    """Les lignes non vides du texte, sans espaces autour."""
    return [ligne.strip() for ligne in texte.splitlines() if ligne.strip()]


def _numeroter(lignes: list[str]) -> str:
    return "\n".join(f"[{numero}] {ligne}" for numero, ligne in enumerate(lignes, start=1))


def _message(lignes: list[str], indices: IndicesPage | None) -> str:
    """Les indices de la page, hors numérotation, puis le texte en lignes numérotées."""
    entete = indices.entete() if indices else ""
    page = baliser("page", page_capturee(_numeroter(lignes)))
    if not entete:
        return page
    return (
        "Indices de la page (ils désignent l'Offre visée) :\n"
        f"{baliser('indices', page_capturee(entete))}\n\n"
        f"Texte numéroté :\n{page}"
    )


_MOTS_VIDES = {"les", "des", "aux", "pour", "chez", "the", "and", "for", "with", "une", "dans"}


def _mots(texte: str | None) -> set[str]:
    mots = re.findall(r"[a-z0-9]+", sans_accents_minuscules(texte or ""))
    return {mot for mot in mots if len(mot) >= 3 and mot not in _MOTS_VIDES}


def _titre_plausible(titre: str | None, indices: IndicesPage) -> bool:
    """Le titre extrait partage un mot significatif avec le `<h1>` ou le titre de la page.
    Sans `<h1>` (zéro ou plusieurs), rien ne désigne l'Offre : pas de contrôle."""
    if not indices.h1 or not titre:
        return True
    return bool(_mots(titre) & (_mots(indices.h1) | _mots(indices.titre_page)))


def _decouper(lignes: list[str], debut: int, fin: int) -> tuple[str | None, str]:
    """Les lignes `debut` à `fin` (numérotées depuis 1) et, à défaut, la raison de leur absence."""
    if debut == 0 and fin == 0:
        return None, "lignes absentes"
    if not 1 <= debut <= len(lignes) or not 1 <= fin <= len(lignes):
        return None, f"lignes hors plage (1 à {len(lignes)})"
    if fin < debut:
        return None, "lignes inversées"
    tranche = "\n".join(lignes[debut - 1 : fin])
    if len(tranche) < TAILLE_MIN_TEXTE:
        return None, f"tranche trop courte (moins de {TAILLE_MIN_TEXTE} caractères)"
    return tranche, ""


class ExtractionEchouee(Exception):
    """Le modèle a répondu, mais sa sortie est inutilisable."""


class ExtractionIndisponible(Exception):
    """Le modèle n'a pas pu être appelé : fournisseur injoignable ou LLM non configuré."""


class Extracteur(Protocol):
    """Port : extrait une Offre d'un texte."""

    async def extraire(self, texte: str, indices: IndicesPage | None = None) -> OffreExtraite: ...


class ExtracteurLLM:
    """Adaptateur du port `Extracteur` sur le Socle LLM (étage `triage`).

    L'appel n'est pas rattaché à une Offre dans le journal des coûts (`offre_id`) : l'Offre n'existe
    pas encore quand on extrait ses champs.
    """

    def __init__(self, socle: SocleLLM, prompt: Prompt | None = None) -> None:
        self._socle = socle
        self._prompt = prompt or Prompt.charger(PROMPT)

    async def extraire(self, texte: str, indices: IndicesPage | None = None) -> OffreExtraite:
        lignes = _lignes(texte[:TEXTE_MAX])
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=_SortieDuModele,
            model_settings=REGLAGES_EXTRACTION,
            retries=1,
        )

        @agent.output_validator
        def exiger_les_lignes(ctx: RunContext[None], sortie: _SortieDuModele) -> _SortieDuModele:
            """Des champs remplis sans corps délimité sont contradictoires : une seule relance."""
            if indices is not None and not _titre_plausible(sortie.titre, indices):
                raise ModelRetry(
                    f"Le titre « {sortie.titre} » ne correspond pas à l'Offre de cette page, dont "
                    f"le titre principal est « {indices.h1} ». Ce sont les cartes d'autres Offres "
                    "(résultats, Offres similaires) qu'il faut ignorer : extrais l'Offre du titre "
                    "principal."
                )
            champs = (sortie.entreprise, sortie.titre, sortie.ville)
            if ctx.retry >= 1 or not any(champs):
                return sortie
            corps, raison = _decouper(lignes, sortie.ligne_debut, sortie.ligne_fin)
            if corps is None:
                raise ModelRetry(
                    f"Tu as reconnu une Offre, mais ses lignes sont inutilisables ({raison}). "
                    "Rends `ligne_debut` et `ligne_fin` : les numéros de la première et de la "
                    "dernière ligne de l'Offre entière, de son intitulé à son profil, ses "
                    "conditions et ses caractéristiques (employeur, contrat)."
                )
            return sortie

        try:
            sortie = (await agent.run(_message(lignes, indices))).output
        except UnexpectedModelBehavior as erreur:
            raise ExtractionEchouee(f"sortie inutilisable : {erreur}") from erreur
        except ModelAPIError as erreur:
            raise ExtractionIndisponible(f"modèle injoignable : {erreur}") from erreur
        corps, raison = _decouper(lignes, sortie.ligne_debut, sortie.ligne_fin)
        if corps is None:  # jamais le texte de l'Offre au journal
            logger.warning(
                "Corps de l'Offre non délimité : %s (lignes %d à %d sur %d)",
                raison,
                sortie.ligne_debut,
                sortie.ligne_fin,
                len(lignes),
            )
        return OffreExtraite(**sortie.model_dump(exclude={"ligne_debut", "ligne_fin"}), texte=corps)
