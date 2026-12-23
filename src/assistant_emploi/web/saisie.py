"""Câblage web de la saisie d'une Offre à la main : les ports d'extraction et la réponse d'erreur,
partagés par `POST /offres` et `POST /candidatures`."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from assistant_emploi.collecte.extraction import (
    Extracteur,
    ExtracteurLLM,
    ExtractionIndisponible,
    IndicesPage,
    OffreExtraite,
)
from assistant_emploi.collecte.saisie import Extraction, ExtractionImpossible
from assistant_emploi.collecte.service import InformationsManquantes
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.llm import SocleLLM
from assistant_emploi.redaction.donnees_personnelles import pseudonymes_des_reglages


class ExtracteurDesReglages:
    """L'extracteur de production : le Socle LLM des réglages, construit à la première
    extraction, pour qu'une configuration LLM incomplète ne gêne pas les Offres saisies entières.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._extracteur: Extracteur | None = None

    async def extraire(self, texte: str, indices: IndicesPage | None = None) -> OffreExtraite:
        if self._extracteur is None:
            try:
                socle = SocleLLM.depuis_reglages(
                    self._settings,
                    get_engine(),
                    pseudonymes=pseudonymes_des_reglages(self._settings),
                )
            except ValueError as erreur:  # LLM_MODE sans clé ni cassettes
                raise ExtractionIndisponible(f"LLM non configuré : {erreur}") from erreur
            self._extracteur = ExtracteurLLM(socle)
        return await self._extracteur.extraire(texte, indices)


def get_extraction(request: Request) -> Extraction:
    return request.app.state.extraction


ExtractionDeLApp = Annotated[Extraction, Depends(get_extraction)]


def erreur_de_saisie(erreur: InformationsManquantes | ExtractionImpossible) -> HTTPException:
    """La réponse HTTP d'une Offre qu'on ne peut pas créer, lisible par machine.

    Le `detail` est `{"message": str, "champs_manquants": [str]}` : `champs_manquants` nomme les
    champs à saisir (`entreprise`, `titre`), pour que l'UI les demande. Le code est 422 quand le
    texte ne donne pas l'entreprise et le titre (ou que la page est vide), 502 quand la page de
    l'URL n'a pas pu être lue, 503 quand le modèle est indisponible ou non configuré.
    """
    statut = erreur.statut if isinstance(erreur, ExtractionImpossible) else 422
    return HTTPException(statut, {"message": str(erreur), "champs_manquants": list(erreur.champs)})
