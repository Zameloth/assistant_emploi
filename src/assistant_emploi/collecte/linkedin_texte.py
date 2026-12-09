"""Le texte complet d'une Offre d'alerte LinkedIn, lu sur sa page publique (#105).

L'email d'alerte ne donne que le titre, l'entreprise et le lieu : l'Adéquation demande donc le
texte à la page invité `https://www.linkedin.com/jobs/view/<id>/`, accessible sans compte. On
réutilise la récupération bornée de `collecte.page` (refus des adresses non publiques) et sa
lecture du JSON-LD `JobPosting`, sinon du bloc de description de la page. Le reste de la page
(connexion, Offres similaires, pied de page) n'est jamais le texte de l'Offre.

Sobriété : une lecture par Offre et par Adéquation (l'appelant), un délai minimal entre deux
lectures, un User-Agent générique, ni cookie ni compte. Un refus (429, 999, redirection vers la
page de connexion, description vide) ou une panne réseau lève `LectureLinkedInRefusee` : on ne
cherche jamais à le contourner, et l'appelant garde le résumé de l'Offre.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import httpx
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.texte import extraire_ville
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.page import (
    DELAI_PAR_DEFAUT,
    PageInaccessible,
    Pages,
    PagesHttpx,
    Resolveur,
    resoudre_hote,
)
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat
from assistant_emploi.horloge import Horloge

logger = logging.getLogger(__name__)

SOURCE = "linkedin"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
"""Générique : ni le nom du projet ni une adresse email."""


class LectureLinkedInRefusee(Exception):
    """LinkedIn n'a pas donné le texte de l'Offre ; le message dit pourquoi."""


@dataclass(frozen=True)
class TexteLinkedIn:
    texte: str
    ville: str | None = None
    contrat: Contrat | None = None


class LecteurLinkedIn(Protocol):
    """Port : le texte d'une Offre LinkedIn d'après son URL."""

    async def lire(self, url: str) -> TexteLinkedIn: ...


class LecteurLinkedInHttp:
    """Adaptateur réel : la page invité par `Pages`, avec un délai minimal entre deux lectures
    et le compte des lectures et des échecs (`part_des_echecs`, journalisée à chaque échec)."""

    def __init__(
        self,
        pages: Pages,
        *,
        horloge: Horloge,
        delai: float,
        attendre: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._pages = pages
        self._horloge = horloge
        self._delai = delai
        self._attendre = attendre
        self._derniere: datetime | None = None
        self._verrou = asyncio.Lock()
        self.lectures = 0
        self.echecs = 0

    @classmethod
    def pour_linkedin(
        cls,
        *,
        horloge: Horloge,
        delai: float,
        client: httpx.AsyncClient | None = None,
        resoudre: Resolveur = resoudre_hote,
    ) -> "LecteurLinkedInHttp":
        client = client or httpx.AsyncClient(timeout=DELAI_PAR_DEFAUT)
        client.headers["User-Agent"] = USER_AGENT
        client.headers["Accept"] = "text/html"
        return cls(PagesHttpx(client, resoudre=resoudre), horloge=horloge, delai=delai)

    @property
    def part_des_echecs(self) -> float:
        return self.echecs / self.lectures if self.lectures else 0.0

    async def lire(self, url: str) -> TexteLinkedIn:
        reference = analyser_url(url)
        if reference is None or reference.source != SOURCE or not reference.cle_source:
            raise LectureLinkedInRefusee(f"{url} n'est pas l'adresse d'une Offre LinkedIn.")
        identifiant = reference.cle_source.split(":", 1)[1]
        async with self._verrou:
            await self._respecter_le_delai()
            self.lectures += 1
            try:
                page = await self._pages.recuperer(
                    f"https://www.linkedin.com/jobs/view/{identifiant}/"
                )
                return _texte_de(page)
            except (PageInaccessible, LectureLinkedInRefusee) as erreur:
                self.echecs += 1
                logger.warning(
                    "Lecture LinkedIn en échec : %s (%s échecs sur %s lectures, %.0f %%)",
                    erreur,
                    self.echecs,
                    self.lectures,
                    100 * self.part_des_echecs,
                    extra={"lectures": self.lectures, "echecs": self.echecs},
                )
                if isinstance(erreur, LectureLinkedInRefusee):
                    raise
                raise LectureLinkedInRefusee(str(erreur)) from erreur
            finally:
                self._derniere = self._horloge.maintenant()

    async def _respecter_le_delai(self) -> None:
        if self._derniere is None:
            return
        ecoule = (self._horloge.maintenant() - self._derniere).total_seconds()
        if ecoule < self._delai:
            await self._attendre(self._delai - ecoule)


def _texte_de(page) -> TexteLinkedIn:
    offre = page.offre
    texte = (offre.texte if offre else None) or page.description_offre
    if not texte or not texte.strip():
        raise LectureLinkedInRefusee(
            "La page n'a pas de description (page de connexion ou Offre retirée)."
        )
    ville = extraire_ville(offre.ville) if offre and offre.ville else None
    return TexteLinkedIn(texte=texte.strip(), ville=ville, contrat=offre.contrat if offre else None)


def appliquer_texte_linkedin(
    session: Session, offre: OffreCanonique, url: str, lu: TexteLinkedIn
) -> Apparition:
    """Pose le texte sur l'Apparition LinkedIn de `url` et reprend la ville et le contrat qui
    manquaient (une valeur connue n'est jamais écrasée), comme `appliquer_enrichissement`."""
    reference = analyser_url(url)
    assert reference is not None and reference.source == SOURCE
    apparition = next(
        a
        for a in offre.apparitions
        if a.source == SOURCE and a.url and _meme_offre(a.url, reference.cle_source)
    )
    apparition.texte = lu.texte
    if not offre.ville and lu.ville:
        offre.ville = lu.ville
    offre.completer_champs(ChampsCollectes(contrat=lu.contrat))
    session.flush()
    return apparition


def _meme_offre(url: str, cle_source: str | None) -> bool:
    autre = analyser_url(url)
    return autre is not None and autre.cle_source == cle_source
