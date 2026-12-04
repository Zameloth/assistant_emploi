"""Enregistrement d'une Offre saisie à la main : texte collé ou URL, avec extraction au besoin.

C'est le chemin commun de `POST /offres` et de `POST /candidatures` : les champs que Théo a
saisis l'emportent, ceux qui manquent à une Offre inconnue sont extraits du texte collé ou de la
page de l'URL, puis l'Offre passe par la déduplication en cascade comme une Offre saisie en
entier. Une Offre déjà connue (même URL, même clé) ne déclenche ni extraction ni appel réseau.
"""

from datetime import datetime, timedelta

from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import FENETRE_PAR_DEFAUT
from assistant_emploi.collecte.extraction import Extracteur, ExtractionEchouee, OffreExtraite
from assistant_emploi.collecte.page import PageInaccessible, Pages
from assistant_emploi.collecte.service import InformationsManquantes, Result, enregistrer_offre


class PageIllisible(Exception):
    """La page de l'URL n'a pas pu être lue ; `champs` reste à saisir à la main."""

    def __init__(self, message: str, champs: tuple[str, ...]) -> None:
        super().__init__(message)
        self.champs = champs


async def enregistrer_offre_saisie(
    session: Session,
    *,
    extracteur: Extracteur,
    pages: Pages,
    vue_le: datetime,
    entreprise: str = "",
    titre: str = "",
    ville: str = "",
    url: str | None = None,
    texte: str | None = None,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
) -> Result:
    """Enregistre l'Offre ; lève `InformationsManquantes` (avec les champs à saisir) quand ni la
    saisie ni l'extraction ne donnent l'entreprise et le titre, `PageIllisible` quand la page
    de l'URL est inaccessible."""

    def enregistrer(extraite: OffreExtraite | None) -> Result:
        extraite = extraite or OffreExtraite()
        return enregistrer_offre(
            session,
            entreprise=entreprise or extraite.entreprise or "",
            titre=titre or extraite.titre or "",
            ville=ville or extraite.ville or "",
            url=url,
            texte=texte or extraite.texte,
            vue_le=vue_le,
            fenetre=fenetre,
        )

    try:
        return await run_in_threadpool(enregistrer, None)
    except InformationsManquantes as manquantes:
        a_saisir = manquantes.champs
    source = texte
    if not source:
        assert url is not None
        try:
            source = await pages.recuperer(url)
        except PageInaccessible as erreur:
            raise PageIllisible(str(erreur), a_saisir) from erreur
    try:
        extraite = await extracteur.extraire(source)
    except ExtractionEchouee:
        raise InformationsManquantes(a_saisir) from None
    if not texte and not extraite.texte:
        extraite = extraite.model_copy(update={"texte": source})  # le texte brut de la page
    return await run_in_threadpool(enregistrer, extraite)
