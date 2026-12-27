"""Enregistrement d'une Offre saisie à la main : texte collé ou URL, avec extraction au besoin.

C'est le chemin commun de `POST /offres` et de `POST /candidatures` : les champs que l'utilisateur a
saisis l'emportent ; ceux qui manquent à une Offre inconnue (entreprise, titre, ville) viennent,
dans l'ordre, de l'API de l'ATS que l'URL révèle, du bloc JSON-LD de la page, puis du modèle
(sur le texte collé ou le texte de la page). Le contrat et le télétravail suivent les mêmes
sources ; quand l'utilisateur a tout saisi, seuls l'ATS et le JSON-LD les donnent (jamais le
modèle). L'Offre passe ensuite par la déduplication en cascade comme une Offre saisie en entier.
Une Offre déjà connue (même URL, même clé) ne déclenche ni extraction ni appel réseau.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.enrichissement import RegistreAts, recuperer_par_lien
from assistant_emploi.collecte.ats.port import BoardInconnu, ErreurAts
from assistant_emploi.collecte.ats.texte import extraire_ville
from assistant_emploi.collecte.dedup import FENETRE_PAR_DEFAUT
from assistant_emploi.collecte.extraction import (
    Extracteur,
    ExtractionEchouee,
    ExtractionIndisponible,
    IndicesPage,
    OffreExtraite,
)
from assistant_emploi.collecte.page import PageInaccessible, Pages
from assistant_emploi.collecte.service import InformationsManquantes, Result, enregistrer_offre
from assistant_emploi.collecte.url import url_sans_identifiant_de_compte

logger = logging.getLogger(__name__)

SEUIL_TEXTE_PAGE = 200
"""Caractères en dessous desquels une page sans JSON-LD est vide : rendue par JavaScript."""
ESSENTIELS = ("entreprise", "titre")
"""Les champs sans lesquels une Offre inconnue ne peut pas être créée."""


@dataclass(frozen=True)
class Extraction:
    """Les ports de l'extraction : le modèle, les pages web et les API des ATS."""

    extracteur: Extracteur
    pages: Pages
    registre_ats: RegistreAts


class ExtractionImpossible(Exception):
    """Les champs manquants n'ont pas pu être extraits, et rien ne permet de s'en passer.

    `statut` est le code HTTP qui convient : 422 (le texte ne donne rien d'exploitable),
    502 (la page de l'URL est inaccessible), 503 (le modèle est indisponible ou non configuré).
    `champs` reste à saisir à la main.
    """

    def __init__(self, message: str, *, statut: int, champs: tuple[str, ...]) -> None:
        super().__init__(message)
        self.statut = statut
        self.champs = champs


def _depuis_ats(offre) -> OffreExtraite:
    return OffreExtraite(
        entreprise=offre.entreprise or None,
        titre=offre.intitule or None,
        ville=extraire_ville(offre.lieu) or None,
        contrat=offre.contrat,
        teletravail=offre.teletravail,
        texte=offre.texte or None,
    )


def _fusion(*sources: OffreExtraite | None) -> OffreExtraite:
    """Les champs de la première source qui les donne."""
    return OffreExtraite(
        **{
            nom: next((v for s in sources if s and (v := getattr(s, nom))), None)
            for nom in OffreExtraite.model_fields
        }
    )


async def enregistrer_offre_saisie(
    session: Session,
    *,
    extraction: Extraction,
    vue_le: datetime,
    entreprise: str = "",
    titre: str = "",
    ville: str = "",
    url: str | None = None,
    texte: str | None = None,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
) -> Result:
    """Enregistre l'Offre ; lève `InformationsManquantes` quand ni la saisie ni l'extraction ne
    donnent l'entreprise et le titre, `ExtractionImpossible` quand l'extraction elle-même échoue
    (page inaccessible ou vide, corps de l'Offre introuvable, modèle indisponible) et que la saisie
    ne suffit pas."""
    saisis = {"entreprise": entreprise, "titre": titre, "ville": ville}
    url = url_sans_identifiant_de_compte(url) if url else None  # avant tout journal

    def enregistrer(extraite: OffreExtraite, requis: tuple[str, ...]) -> Result:
        return enregistrer_offre(
            session,
            entreprise=entreprise or extraite.entreprise or "",
            titre=titre or extraite.titre or "",
            ville=ville or extraite.ville or "",
            url=url,
            texte=texte or extraite.texte,
            collectes=extraite.champs,
            vue_le=vue_le,
            fenetre=fenetre,
            champs_requis=requis,
        )

    try:
        result = await asyncio.to_thread(enregistrer, OffreExtraite(), tuple(saisis))
    except InformationsManquantes as manquantes:
        a_extraire = manquantes.champs
    else:
        if result.creee and url and not texte:
            await _completer_par_le_structure(session, result, extraction, url, entreprise)
        return result
    essentiels = tuple(c for c in ESSENTIELS if c in a_extraire)
    try:
        extraite = await _extraire(extraction, texte=texte, url=url, saisis=saisis)
    except ExtractionImpossible as echec:
        if essentiels:
            raise ExtractionImpossible(
                str(echec), statut=echec.statut, champs=essentiels
            ) from echec
        logger.info("Extraction impossible, Offre créée avec la seule saisie : %s", echec)
        extraite = OffreExtraite()
    return await asyncio.to_thread(enregistrer, extraite, ESSENTIELS)


async def _completer_par_le_structure(
    session: Session, result: Result, extraction: Extraction, url: str, entreprise: str
) -> None:
    """L'utilisateur a tout saisi : l'URL ne sert plus qu'à trouver, sans le modèle, le contrat et
    le télétravail que l'API de l'ATS ou le JSON-LD de la page donnent. Un échec de lecture
    n'empêche rien : l'Offre est déjà créée."""
    try:
        structuree, _, _ = await _lire_url(extraction, url, entreprise)
    except ExtractionImpossible as echec:
        logger.info("Contrat et télétravail non lus sur %s : %s", url, echec)
        return
    if structuree is not None:
        await asyncio.to_thread(result.offre.completer_champs, structuree.champs)
        await asyncio.to_thread(session.flush)


async def _extraire(
    extraction: Extraction, *, texte: str | None, url: str | None, saisis: dict[str, str]
) -> OffreExtraite:
    structuree: OffreExtraite | None = None
    source, indices = texte or "", None
    if not texte:
        assert url is not None
        structuree, source, indices = await _lire_url(extraction, url, saisis["entreprise"])
    a_chercher = [c for c, v in saisis.items() if not v and not getattr(structuree, c, None)]
    du_modele = None
    if a_chercher:
        try:
            du_modele = await _par_le_modele(extraction, source, indices)
        except ExtractionImpossible:
            if any(not saisis[c] and not getattr(structuree, c, None) for c in ESSENTIELS):
                raise
            logger.info("Modèle indisponible : les champs structurés et la saisie suffisent")
    extraite = _fusion(structuree, du_modele)
    # Jamais le texte brut de la page : c'est surtout de la navigation. Sans corps d'Offre,
    # l'entreprise et le titre doivent venir de la saisie ou d'une source structurée.
    sans_corps = not texte and not extraite.texte
    if sans_corps and not all(saisis[c] or getattr(structuree, c, None) for c in ESSENTIELS):
        raise ExtractionImpossible(
            "Le texte de l'Offre n'a pas pu être lu sur la page : collez le texte de l'Offre.",
            statut=422,
            champs=tuple(c for c in ESSENTIELS if not saisis[c]),
        )
    return extraite


async def _par_le_modele(
    extraction: Extraction, source: str, indices: IndicesPage | None
) -> OffreExtraite:
    try:
        return await extraction.extracteur.extraire(source, indices)
    except ExtractionEchouee as erreur:
        logger.warning("Sortie du modèle inutilisable", exc_info=erreur)
        raise ExtractionImpossible(
            "Le modèle n'a pas pu lire cette Offre : collez le texte de l'Offre.",
            statut=422,
            champs=(),
        ) from erreur
    except ExtractionIndisponible as erreur:
        logger.warning("Extraction indisponible", exc_info=erreur)
        raise ExtractionImpossible(
            "L'extraction par le modèle est indisponible pour le moment.", statut=503, champs=()
        ) from erreur


async def _lire_url(
    extraction: Extraction, url: str, entreprise: str
) -> tuple[OffreExtraite | None, str, IndicesPage | None]:
    """Les champs structurés de l'URL (API de l'ATS, sinon JSON-LD de la page), son texte et,
    pour une page, ses indices."""
    try:
        offre_ats = await asyncio.to_thread(
            recuperer_par_lien, url, extraction.registre_ats, entreprise=entreprise or None
        )
    except (ErreurAts, BoardInconnu) as erreur:
        logger.info("ATS indisponible pour %s, repli sur la page : %s", url, erreur)
        offre_ats = None
    if offre_ats is not None:
        return _depuis_ats(offre_ats), offre_ats.texte, None
    try:
        page = await extraction.pages.recuperer(url)
    except PageInaccessible as erreur:
        raise ExtractionImpossible(str(erreur), statut=502, champs=()) from erreur
    if page.offre is None and len(page.texte) < SEUIL_TEXTE_PAGE:
        raise ExtractionImpossible(
            "La page ne contient presque pas de texte (rendue par JavaScript ?) : "
            "collez le texte de l'Offre.",
            statut=422,
            champs=(),
        )
    return page.offre, page.texte, page.indices
