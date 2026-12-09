"""Le texte complet d'une Offre d'alerte LinkedIn, lu sur sa page publique (#105).

L'email d'alerte ne donne que le titre, l'entreprise et le lieu : l'Adéquation lit donc le texte à
l'endpoint invité `https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/<id>`, puis, s'il est
refusé, à la page publique `https://www.linkedin.com/jobs/view/<id>/`, toutes deux accessibles sans
compte. Les deux lectures sont une seule tentative de l'Offre. On réutilise la récupération bornée
de `collecte.page` (refus des adresses non publiques) : le texte est la description du JSON-LD
`JobPosting` s'il y en a un, sinon le bloc `show-more-less-html__markup`. Le reste de la page
(connexion, Offres similaires, pied de page) n'est jamais le texte de l'Offre.

Sobriété : une tentative par Offre (l'appelant), un délai minimal entre deux requêtes, un
User-Agent générique, ni cookie ni compte. Un refus (429, 999, redirection vers la page de
connexion, description vide) ou une panne réseau lève `LectureLinkedInRefusee` : on ne cherche
jamais à le contourner, et l'appelant garde le résumé de l'Offre.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from assistant_emploi.collecte.ats.enrichissement import completer_offre
from assistant_emploi.collecte.ats.texte import normaliser_contrat
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.page import (
    DELAI_PAR_DEFAUT,
    Page,
    PageInaccessible,
    Pages,
    PagesHttpx,
    Resolveur,
    resoudre_hote,
)
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat

logger = logging.getLogger(__name__)

SOURCE = "linkedin"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
"""Générique : ni le nom du projet ni une adresse email."""

CLASSE_DESCRIPTION = "show-more-less-html__markup"
"""La classe du bloc qui porte la description de l'Offre."""
CLASSE_CRITERES = "description__job-criteria-list"
"""La classe de la liste des critères (niveau, type d'emploi, fonction, secteurs)."""
CLASSES_BLOCS = (CLASSE_DESCRIPTION, CLASSE_CRITERES)

_STATUTS_DEFINITIFS = {404, 410}
_CHEMINS_DE_CONNEXION = ("/authwall", "/login", "/uas/login")
_TYPE_D_EMPLOI = {"employment type", "type d'emploi", "type d’emploi"}


class LectureLinkedInRefusee(Exception):
    """LinkedIn n'a pas donné le texte de l'Offre ; le message dit pourquoi.

    `definitif` : l'Offre n'a pas de texte à attendre (404 ou 410, ou redirection vers la page de
    connexion). Un refus passager (429, 999, 5xx, panne réseau, délai, page servie sans
    description : peut-être un défi anti-robot) se reprend à la prochaine lecture."""

    def __init__(self, message: str, *, definitif: bool = False) -> None:
        super().__init__(message)
        self.definitif = definitif


@dataclass(frozen=True)
class TexteLinkedIn:
    texte: str
    ville: str | None = None
    contrat: Contrat | None = None
    """Le contrat du JSON-LD, sinon du « Type d'emploi » des critères (« Stage », « Freelance »…).
    « Temps plein » n'en est pas un, et un libellé inconnu reste inconnu. Les critères ne disent
    rien du télétravail : il n'est jamais déduit de la page."""


class PagesLinkedIn(Protocol):
    """Port : le texte d'une Offre d'après son URL LinkedIn."""

    async def lire(self, url: str) -> TexteLinkedIn: ...


class PagesLinkedInHttp:
    """Adaptateur réel : l'endpoint invité puis la page publique par `Pages`, avec un délai minimal
    entre deux requêtes (temps monotone) et le compte des tentatives et de leurs échecs, journalisé
    à chaque échec."""

    def __init__(
        self,
        pages: Pages,
        *,
        delai: float,
        attendre: Callable[[float], Awaitable[None]] = asyncio.sleep,
        maintenant: Callable[[], float] = time.monotonic,
    ) -> None:
        self._pages = pages
        self._delai = delai
        self._attendre = attendre
        self._maintenant = maintenant
        self._derniere: float | None = None
        self._verrou = asyncio.Lock()
        self.lectures = 0
        self.echecs = 0

    @classmethod
    def pour_linkedin(
        cls,
        *,
        delai: float,
        client: httpx.AsyncClient | None = None,
        resoudre: Resolveur = resoudre_hote,
        attendre: Callable[[float], Awaitable[None]] = asyncio.sleep,
        maintenant: Callable[[], float] = time.monotonic,
    ) -> "PagesLinkedInHttp":
        client = client or httpx.AsyncClient(timeout=DELAI_PAR_DEFAUT)
        client.headers["User-Agent"] = USER_AGENT
        client.headers["Accept"] = "text/html"
        pages = PagesHttpx(client, resoudre=resoudre, classes_blocs=CLASSES_BLOCS)
        return cls(pages, delai=delai, attendre=attendre, maintenant=maintenant)

    async def lire(self, url: str) -> TexteLinkedIn:
        reference = analyser_url(url)
        if reference is None or reference.source != SOURCE or not reference.id_source:
            raise LectureLinkedInRefusee(f"{url} n'est pas l'adresse d'une Offre LinkedIn.")
        identifiant = reference.id_source
        adresses = (
            f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{identifiant}",
            f"https://www.linkedin.com/jobs/view/{identifiant}/",
        )
        async with self._verrou:
            self.lectures += 1
            refus: list[LectureLinkedInRefusee] = []
            for adresse in adresses:
                try:
                    return await self._lire_une(adresse)
                except LectureLinkedInRefusee as erreur:
                    refus.append(erreur)
            self.echecs += 1
            # Définitif seulement si les deux adresses le disent : l'une a pu être limitée.
            final = LectureLinkedInRefusee(
                " puis ".join(str(erreur) for erreur in refus),
                definitif=all(erreur.definitif for erreur in refus),
            )
            logger.warning(
                "Lecture LinkedIn en échec %s : %s (%s échecs sur %s tentatives, %.0f %%)",
                "définitif" if final.definitif else "passager",
                final,
                self.echecs,
                self.lectures,
                100 * self.echecs / self.lectures,
                extra={"lectures": self.lectures, "echecs": self.echecs},
            )
            raise final

    async def _lire_une(self, adresse: str) -> TexteLinkedIn:
        if self._derniere is not None:
            attente = self._delai - (self._maintenant() - self._derniere)
            if attente > 0:
                await self._attendre(attente)
        try:
            return _texte_de(await self._pages.recuperer(adresse))
        except PageInaccessible as erreur:
            raise LectureLinkedInRefusee(
                str(erreur),
                definitif=erreur.statut in _STATUTS_DEFINITIFS and _est_linkedin(erreur.hote),
            ) from erreur
        finally:
            self._derniere = self._maintenant()


def _contrat_des_criteres(criteres: str | None) -> Contrat | None:
    """Le « Type d'emploi » de la liste de critères : le libellé suit son intitulé, une ligne
    chacun. Un contrat « autre » (libellé inconnu) n'est pas gardé : mieux vaut l'inconnu."""
    lignes = (criteres or "").splitlines()
    for intitule, libelle in zip(lignes, lignes[1:], strict=False):
        if intitule.strip().casefold() in _TYPE_D_EMPLOI:
            contrat = normaliser_contrat(libelle)
            return None if contrat == "autre" else contrat
    return None


def _est_une_page_de_connexion(url: str | None) -> bool:
    """La redirection a mené à la page de connexion : seul refus d'une page servie que l'on tient
    pour définitif. Une page vide sans cela peut être un défi anti-robot : passager."""
    morceaux = urlsplit(url or "")
    return _est_linkedin(morceaux.hostname) and morceaux.path.startswith(_CHEMINS_DE_CONNEXION)


def _est_linkedin(hote: str | None) -> bool:
    """Seul un hôte de LinkedIn peut dire que l'Offre est disparue ou derrière la connexion : une
    redirection vers un autre hôte n'est qu'un refus passager."""
    return hote is not None and (hote == "linkedin.com" or hote.endswith(".linkedin.com"))


def _texte_de(page: Page) -> TexteLinkedIn:
    offre = page.offre
    texte = (offre.texte if offre else None) or page.blocs.get(CLASSE_DESCRIPTION)
    if not texte or not texte.strip():
        connexion = _est_une_page_de_connexion(page.url_finale)
        raise LectureLinkedInRefusee(
            "La page n'a pas de description"
            + (
                " (redirigée vers la page de connexion)."
                if connexion
                else " (défi ou Offre retirée)."
            ),
            definitif=connexion,
        )
    contrat = (offre.contrat if offre else None) or _contrat_des_criteres(
        page.blocs.get(CLASSE_CRITERES)
    )
    return TexteLinkedIn(texte=texte.strip(), ville=offre.ville if offre else None, contrat=contrat)


def apparition_a_lire(offre: OffreCanonique) -> Apparition | None:
    """L'Apparition LinkedIn dont la page reste à lire : l'Offre n'a encore aucun texte (ni d'ATS,
    ni d'email), et aucune lecture n'a déjà été refusée."""
    if offre.texte_le_plus_long is not None:
        return None
    return next(
        (
            a
            for a in offre.apparitions
            if a.source == SOURCE and a.url and a.lecture_texte_echouee_le is None
        ),
        None,
    )


def _apparition_de(offre: OffreCanonique, url: str) -> Apparition:
    reference = analyser_url(url)
    apparition = next(
        (
            a
            for a in offre.apparitions
            if a.source == SOURCE
            and a.url
            and (autre := analyser_url(a.url)) is not None
            and reference is not None
            and autre.cle_source == reference.cle_source
        ),
        None,
    )
    if apparition is None:
        raise ValueError(f"L'Offre {offre.id} n'a pas d'Apparition LinkedIn pour {url}.")
    return apparition


def appliquer_texte_linkedin(
    offre: OffreCanonique, url: str, lu: TexteLinkedIn, quand: datetime
) -> Apparition:
    """Pose le texte sur l'Apparition LinkedIn de `url`, à la date `quand`, et reprend la ville et
    le contrat qui manquaient (une valeur connue n'est jamais écrasée), comme
    `appliquer_enrichissement`."""
    apparition = _apparition_de(offre, url)
    apparition.texte_lu_le = quand
    completer_offre(
        offre,
        apparition,
        texte=lu.texte,
        lieu=lu.ville,
        champs=ChampsCollectes(contrat=lu.contrat),
    )
    return apparition


def noter_lecture_echouee(offre: OffreCanonique, url: str, quand: datetime) -> None:
    """Garde la trace du refus : l'Offre n'est plus lue ni reprise par le rattrapage."""
    _apparition_de(offre, url).lecture_texte_echouee_le = quand
