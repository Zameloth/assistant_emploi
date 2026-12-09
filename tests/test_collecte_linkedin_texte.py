"""La lecture de la page publique d'une Offre LinkedIn, sans compte (#105).

Les pages sont des fixtures synthétiques qui reprennent la structure de la page publique et du
fragment de l'endpoint invité ; aucun test n'ouvre de connexion.
"""

import asyncio
import logging
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from assistant_emploi.collecte.linkedin_texte import (
    CLASSES_BLOCS,
    LectureLinkedInRefusee,
    PagesLinkedInHttp,
    TexteLinkedIn,
)
from assistant_emploi.collecte.page import Page, PageInaccessible, lire_page

FIXTURES = Path(__file__).parent / "fixtures" / "linkedin"
URL_EMAIL = "https://www.linkedin.com/comm/jobs/view/4000000001/?trackingId=abc"
URL_INVITE = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4000000001"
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
        page = lire_page((FIXTURES / reponse).read_text(), classes_blocs=CLASSES_BLOCS)
        # La page de connexion est celle où une redirection a mené ; les autres, l'adresse lue.
        finale = "https://www.linkedin.com/authwall?trk=x" if reponse == "authwall.html" else url
        return replace(page, url_finale=finale)


class Temps:
    """Un temps monotone réglable, et un `sleep` qui le fait avancer."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.attentes: list[float] = []

    def maintenant(self) -> float:
        return self.t

    async def attendre(self, secondes: float) -> None:
        self.attentes.append(secondes)
        self.t += secondes


def _pages(pages: PagesFausses, *, delai: float = 0.0, temps: Temps | None = None):
    temps = temps or Temps()
    return PagesLinkedInHttp(
        pages, delai=delai, attendre=temps.attendre, maintenant=temps.maintenant
    )


def _lire(lecteur: PagesLinkedInHttp, url: str = URL_EMAIL) -> TexteLinkedIn:
    return asyncio.run(lecteur.lire(url))


def test_l_endpoint_invite_est_lu_en_premier_et_donne_le_texte_le_contrat_et_pas_le_bruit():
    pages = PagesFausses("guest_offre.html")

    lu = _lire(_pages(pages))

    assert pages.urls == [URL_INVITE]  # l'ID vient de l'URL de l'email, pas son lien de suivi
    assert lu.texte.startswith("Le stage")
    assert "Python, scikit-learn" in lu.texte.splitlines()
    for bruit in ("Offres similaires", "Voir plus", "Ingénierie et informatique"):
        assert bruit not in lu.texte
    assert lu.contrat == "stage"  # « Type d'emploi » de la liste de critères
    assert lu.ville is None  # le fragment n'a pas de JSON-LD, et la ville vient de l'email


def test_la_page_publique_sert_de_repli_si_l_endpoint_invite_est_refuse():
    pages = PagesFausses(PageInaccessible("linkedin.com a répondu 429."), "offre_sans_json_ld.html")

    lu = _lire(_pages(pages))

    assert pages.urls == [URL_INVITE, URL_PUBLIQUE]
    assert lu.texte.startswith("Le poste")
    assert "CDI, hybride (2 jours sur site)." in lu.texte
    assert "Connectez-vous" not in lu.texte
    assert lu.contrat is None  # « Temps plein » n'est pas un contrat


def test_un_endpoint_invite_sans_description_est_un_refus_qui_laisse_le_repli():
    pages = PagesFausses("description_vide.html", "offre_json_ld.html")

    lu = _lire(_pages(pages))

    assert pages.urls == [URL_INVITE, URL_PUBLIQUE]
    assert "Construire des pipelines d'entraînement en Python et PyTorch" in lu.texte.splitlines()
    assert lu.ville == "Paris"
    assert "Texte tronqué en doublon" not in lu.texte


def test_les_deux_lectures_sont_separees_par_le_delai_et_ne_font_qu_une_tentative():
    temps = Temps()
    lecteur = _pages(
        PagesFausses(PageInaccessible("429"), "offre_json_ld.html"), delai=30.0, temps=temps
    )

    _lire(lecteur)

    assert temps.attentes == [30.0]
    assert (lecteur.lectures, lecteur.echecs) == (1, 0)


@pytest.mark.parametrize("page", ["authwall.html", "description_vide.html"])
def test_une_page_de_connexion_ou_sans_description_aux_deux_adresses_est_un_refus(page):
    pages = PagesFausses(page, page)

    with pytest.raises(LectureLinkedInRefusee):
        _lire(_pages(pages))

    assert pages.urls == [URL_INVITE, URL_PUBLIQUE]


@pytest.mark.parametrize("erreur", ["429", "999", "délai"])
def test_un_refus_http_ou_une_panne_reseau_aux_deux_adresses_est_un_refus(erreur):
    refus = PageInaccessible(f"linkedin.com a répondu {erreur} pour cette page.")

    with pytest.raises(LectureLinkedInRefusee, match=erreur):
        _lire(_pages(PagesFausses(refus, refus)))


def test_une_url_qui_n_est_pas_celle_d_une_offre_linkedin_n_ouvre_aucune_connexion():
    pages = PagesFausses()

    with pytest.raises(LectureLinkedInRefusee):
        _lire(_pages(pages), "https://boards.greenhouse.io/lumenanalytics/jobs/1000002")

    assert pages.urls == []


def test_le_delai_minimal_separe_deux_offres_et_se_mesure_sans_horloge_murale():
    temps = Temps()
    lecteur = _pages(PagesFausses(*["guest_offre.html"] * 3), delai=5.0, temps=temps)

    _lire(lecteur)  # la première lecture n'attend pas
    temps.t += 2
    _lire(lecteur, "https://www.linkedin.com/comm/jobs/view/4000000002/")  # 3 s à attendre
    temps.t += 9
    _lire(lecteur, "https://www.linkedin.com/comm/jobs/view/4000000003/")  # le délai est passé

    assert temps.attentes == [3.0]


def test_un_refus_complet_compte_une_fois_dans_les_echecs_et_est_journalise(caplog):
    lecteur = _pages(PagesFausses("guest_offre.html", "authwall.html", "authwall.html"))

    with caplog.at_level(logging.INFO):
        _lire(lecteur)
        with pytest.raises(LectureLinkedInRefusee):
            _lire(lecteur)

    assert (lecteur.lectures, lecteur.echecs) == (2, 1)
    echec = next(r for r in caplog.records if r.levelno == logging.WARNING)
    assert (echec.lectures, echec.echecs) == (2, 1)  # type: ignore[attr-defined]
    assert "50 %" in echec.getMessage()


def test_la_lecture_reelle_n_envoie_ni_cookie_ni_nom_ni_email_et_ne_contourne_pas_un_refus():
    vues: list[httpx.Request] = []

    def repondre(requete: httpx.Request) -> httpx.Response:
        vues.append(requete)
        return httpx.Response(429, text="trop de requêtes")

    async def public(hote: str) -> list[str]:
        return ["8.8.8.8"]

    temps = Temps()
    lecteur = PagesLinkedInHttp.pour_linkedin(
        delai=0.0,
        client=httpx.AsyncClient(transport=httpx.MockTransport(repondre)),
        resoudre=public,
        attendre=temps.attendre,
        maintenant=temps.maintenant,
    )

    with pytest.raises(LectureLinkedInRefusee, match="429"):
        _lire(lecteur)

    assert [str(r.url) for r in vues] == [URL_INVITE, URL_PUBLIQUE]  # une tentative, sans insister
    for requete in vues:
        assert "cookie" not in requete.headers
        agent = requete.headers["user-agent"]
        assert "assistant" not in agent.lower() and "@" not in agent


def _refus(*reponses: str | Exception) -> LectureLinkedInRefusee:
    with pytest.raises(LectureLinkedInRefusee) as erreur:
        _lire(_pages(PagesFausses(*reponses)))
    return erreur.value


def _http(statut: int) -> PageInaccessible:
    return PageInaccessible(
        f"linkedin.com a répondu {statut}.", statut=statut, hote="www.linkedin.com"
    )


@pytest.mark.parametrize(
    ("reponses", "definitif"),
    [
        ((_http(404), _http(404)), True),
        ((_http(410), _http(404)), True),
        (("authwall.html", "authwall.html"), True),  # redirigée vers la page de connexion
        (("description_vide.html", "description_vide.html"), False),  # peut-être un défi anti-robot
        ((_http(429), _http(429)), False),
        ((_http(999), _http(429)), False),
        ((_http(503), _http(503)), False),
        ((PageInaccessible("Le délai est dépassé."),) * 2, False),  # panne réseau
        ((_http(404), _http(429)), False),  # un seul des deux dit « disparue »
        (("description_vide.html", _http(429)), False),
        (("description_vide.html", "authwall.html"), False),  # un seul des deux le dit
    ],
)
def test_seul_un_refus_definitif_est_distingue_d_un_refus_passager(reponses, definitif):
    assert _refus(*reponses).definitif is definitif


@pytest.mark.parametrize(
    "redirection", ["/authwall?trk=x", "/login", "/uas/login?session_redirect=y"]
)
def test_une_redirection_vers_une_page_de_connexion_linkedin_est_definitive(redirection):
    def repondre(requete: httpx.Request) -> httpx.Response:
        if requete.url.path.startswith(("/jobs-guest", "/jobs/view")):
            return httpx.Response(302, headers={"location": redirection})
        return httpx.Response(
            200,
            text=(FIXTURES / "authwall.html").read_text(),
            headers={"content-type": "text/html"},
        )

    async def public(hote: str) -> list[str]:
        return ["8.8.8.8"]

    temps = Temps()
    lecteur = PagesLinkedInHttp.pour_linkedin(
        delai=0.0,
        client=httpx.AsyncClient(transport=httpx.MockTransport(repondre)),
        resoudre=public,
        attendre=temps.attendre,
        maintenant=temps.maintenant,
    )

    with pytest.raises(LectureLinkedInRefusee) as erreur:
        _lire(lecteur)

    assert erreur.value.definitif is True


def test_un_defi_anti_robot_servi_en_200_sans_description_ne_marque_pas_l_offre():
    page = "<html><head><meta http-equiv='refresh' content='1;url=https://www.linkedin.com'></head></html>"

    def repondre(requete: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=page, headers={"content-type": "text/html"})

    async def public(hote: str) -> list[str]:
        return ["8.8.8.8"]

    lecteur = PagesLinkedInHttp.pour_linkedin(
        delai=0.0,
        client=httpx.AsyncClient(transport=httpx.MockTransport(repondre)),
        resoudre=public,
        attendre=Temps().attendre,
    )

    with pytest.raises(LectureLinkedInRefusee) as erreur:
        _lire(lecteur)

    assert erreur.value.definitif is False


def _lecteur_avec_redirection(repondre):
    async def public(hote: str) -> list[str]:
        return ["8.8.8.8"]

    return PagesLinkedInHttp.pour_linkedin(
        delai=0.0,
        client=httpx.AsyncClient(transport=httpx.MockTransport(repondre)),
        resoudre=public,
        attendre=Temps().attendre,
    )


@pytest.mark.parametrize(
    ("hote", "statut", "chemin", "definitif"),
    [
        ("evil.example", 200, "/login", False),
        ("evil.example", 404, "/jobs/view/4000000001/", False),
        ("evil.example", 200, "/authwall", False),
        ("fr.linkedin.com", 200, "/authwall", True),
        ("www.linkedin.com", 404, "/gone", True),
        ("notlinkedin.com", 200, "/login", False),
    ],
)
def test_seul_un_hote_linkedin_rend_un_refus_definitif(hote, statut, chemin, definitif):
    def repondre(requete: httpx.Request) -> httpx.Response:
        if requete.url.host == "www.linkedin.com" and requete.url.path != "/gone":
            return httpx.Response(302, headers={"location": f"https://{hote}{chemin}"})
        corps = (FIXTURES / "authwall.html").read_text()
        return httpx.Response(statut, text=corps, headers={"content-type": "text/html"})

    with pytest.raises(LectureLinkedInRefusee) as erreur:
        _lire(_lecteur_avec_redirection(repondre))

    assert erreur.value.definitif is definitif


def test_le_log_d_un_echec_cite_les_deux_refus(caplog):
    lecteur = _pages(PagesFausses(_http(429), _http(404)))

    with caplog.at_level(logging.WARNING), pytest.raises(LectureLinkedInRefusee):
        _lire(lecteur)

    message = caplog.records[-1].getMessage()
    assert "passager" in message and "429" in message and "404" in message
