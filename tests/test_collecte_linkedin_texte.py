"""La lecture de la page publique d'une Offre LinkedIn, sans compte (#105).

Les pages sont des fixtures synthétiques qui reprennent la structure de la page invité ; aucun
test n'ouvre de connexion.
"""

import asyncio
import logging
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from assistant_emploi.collecte.linkedin_texte import (
    LecteurLinkedInHttp,
    LectureLinkedInRefusee,
    TexteLinkedIn,
)
from assistant_emploi.collecte.page import Page, PageInaccessible, lire_page
from assistant_emploi.horloge import PARIS, HorlogeReglable

INSTANT = datetime(2026, 12, 9, 9, 0, tzinfo=PARIS)
FIXTURES = Path(__file__).parent / "fixtures" / "linkedin"
URL_EMAIL = "https://www.linkedin.com/comm/jobs/view/4000000001/"
URL_PUBLIQUE = "https://www.linkedin.com/jobs/view/4000000001/"


class PagesFausses:
    """Le port `Pages` : une page par appel, ou l'erreur donnée."""

    def __init__(self, *reponses: str | Exception) -> None:
        self.reponses = list(reponses)
        self.urls: list[str] = []

    async def recuperer(self, url: str) -> Page:
        self.urls.append(url)
        reponse = self.reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return lire_page((FIXTURES / reponse).read_text())


def _lecteur(pages: PagesFausses, *, delai: float = 0.0, horloge=None, attendre=None):
    horloge = horloge or HorlogeReglable(INSTANT)

    async def _attendre(secondes: float) -> None:
        horloge.avancer(timedelta(seconds=secondes))

    return LecteurLinkedInHttp(pages, horloge=horloge, delai=delai, attendre=attendre or _attendre)


def _lire(lecteur: LecteurLinkedInHttp, url: str = URL_EMAIL) -> TexteLinkedIn:
    return asyncio.run(lecteur.lire(url))


def test_la_description_du_json_ld_est_le_texte_de_l_offre_avec_sa_ville():
    pages = PagesFausses("offre_json_ld.html")

    lu = _lire(_lecteur(pages))

    assert pages.urls == [URL_PUBLIQUE]  # la page invité, pas le lien de suivi de l'email
    assert lu.ville == "Paris"
    assert "Construire des pipelines d'entraînement en Python et PyTorch" in lu.texte.splitlines()
    assert "Texte tronqué en doublon" not in lu.texte
    assert "Offres similaires" not in lu.texte


def test_sans_json_ld_le_texte_est_le_bloc_de_description():
    lu = _lire(_lecteur(PagesFausses("offre_sans_json_ld.html")))

    assert lu.texte.startswith("Le poste")
    assert "CDI, hybride (2 jours sur site)." in lu.texte
    assert "Offres similaires" not in lu.texte
    assert "Connectez-vous" not in lu.texte
    assert lu.ville is None


@pytest.mark.parametrize("page", ["authwall.html", "description_vide.html"])
def test_une_page_de_connexion_ou_sans_description_est_un_refus(page):
    with pytest.raises(LectureLinkedInRefusee):
        _lire(_lecteur(PagesFausses(page)))


@pytest.mark.parametrize("erreur", ["429", "999", "délai"])
def test_un_refus_http_ou_une_panne_reseau_est_un_refus(erreur):
    pages = PagesFausses(PageInaccessible(f"linkedin.com a répondu {erreur} pour cette page."))

    with pytest.raises(LectureLinkedInRefusee, match=erreur):
        _lire(_lecteur(pages))


def test_une_url_qui_n_est_pas_celle_d_une_offre_linkedin_n_ouvre_aucune_connexion():
    pages = PagesFausses()

    with pytest.raises(LectureLinkedInRefusee):
        _lire(_lecteur(pages), "https://boards.greenhouse.io/lumenanalytics/jobs/1000002")

    assert pages.urls == []


def test_deux_lectures_sont_separees_par_le_delai_minimal():
    horloge = HorlogeReglable(INSTANT)
    attentes: list[float] = []

    async def attendre(secondes: float) -> None:
        attentes.append(secondes)
        horloge.avancer(timedelta(seconds=secondes))

    lecteur = _lecteur(
        PagesFausses("offre_json_ld.html", "offre_json_ld.html", "offre_json_ld.html"),
        delai=5.0,
        horloge=horloge,
        attendre=attendre,
    )

    _lire(lecteur)  # la première lecture n'attend pas
    horloge.avancer(timedelta(seconds=2))
    _lire(lecteur)  # 3 s à attendre
    horloge.avancer(timedelta(seconds=9))
    _lire(lecteur)  # le délai est passé

    assert attentes == [3.0]


def test_un_refus_compte_dans_la_part_des_echecs_et_est_journalise(caplog):
    lecteur = _lecteur(PagesFausses("offre_json_ld.html", "authwall.html"))

    with caplog.at_level(logging.INFO):
        _lire(lecteur)
        with pytest.raises(LectureLinkedInRefusee):
            _lire(lecteur)

    assert (lecteur.lectures, lecteur.echecs) == (2, 1)
    echec = next(r for r in caplog.records if r.levelno == logging.WARNING)
    assert (echec.lectures, echec.echecs) == (2, 1)  # type: ignore[attr-defined]
    assert "50 %" in echec.getMessage()


def test_la_lecture_reelle_n_envoie_ni_cookie_ni_nom_ni_email_et_suit_un_refus_sans_le_contourner():
    vues: list[httpx.Request] = []

    def repondre(requete: httpx.Request) -> httpx.Response:
        vues.append(requete)
        return httpx.Response(429, text="trop de requêtes")

    async def public(hote: str) -> list[str]:
        return ["8.8.8.8"]

    client = httpx.AsyncClient(transport=httpx.MockTransport(repondre))
    lecteur = LecteurLinkedInHttp.pour_linkedin(
        horloge=HorlogeReglable(INSTANT), delai=0.0, client=client, resoudre=public
    )

    with pytest.raises(LectureLinkedInRefusee, match="429"):
        _lire(lecteur)

    (requete,) = vues  # une seule tentative
    assert "cookie" not in requete.headers
    agent = requete.headers["user-agent"]
    assert "assistant" not in agent.lower() and "@" not in agent
