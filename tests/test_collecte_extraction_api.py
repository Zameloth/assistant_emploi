"""L'extraction d'une Offre depuis un texte ou une page inconnue, au seam des API qui
enregistrent une Offre : `POST /offres` et `POST /candidatures` (extracteur et pages simulés)."""

from datetime import datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.extraction import ExtractionEchouee, OffreExtraite
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.page import PageInaccessible
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable

PERSONA = Path(__file__).parent / "fixtures" / "persona"
ANNONCE = "Brasserie Numérique recrute un Ingénieur data à Lyon."
URL = "https://carrieres.brasserie-numerique.example/offres/ingenieur-data"


class ExtracteurSimule:
    def __init__(self, offre: OffreExtraite | Exception):
        self._offre = offre
        self.textes: list[str] = []

    async def extraire(self, texte: str) -> OffreExtraite:
        self.textes.append(texte)
        if isinstance(self._offre, Exception):
            raise self._offre
        return self._offre


class PagesSimulees:
    def __init__(self, page: str | Exception = "Texte de la page"):
        self._page = page
        self.urls: list[str] = []

    async def recuperer(self, url: str) -> str:
        self.urls.append(url)
        if isinstance(self._page, Exception):
            raise self._page
        return self._page


COMPLETE = OffreExtraite(
    entreprise="Brasserie Numérique",
    titre="Ingénieur data",
    ville="Lyon",
    contrat="cdi",
    teletravail="hybride",
    texte="Le texte de l'Offre, nettoyé.",
)


@pytest.fixture
def monter(engine, client_web, tmp_path):
    def _monter(extracteur, pages=None):
        client = client_web(
            job_queue=App(connector=InMemoryConnector()),
            extracteur=extracteur,
            pages=pages or PagesSimulees(),
            depot=depot_factice(PERSONA, tmp_path / "depot"),
            horloge=HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)),
        )

        def session_de_test():
            with Session(engine) as session:
                yield session

        client.app.dependency_overrides[get_session] = session_de_test
        return client

    return _monter


def test_un_texte_colle_sans_aucun_champ_cree_une_offre_aux_champs_extraits(monter, engine):
    extracteur = ExtracteurSimule(COMPLETE)

    reponse = monter(extracteur).post("/api/offres", json={"texte": ANNONCE})

    assert reponse.status_code == 201
    assert extracteur.textes == [ANNONCE]
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie Numérique",
            "Ingénieur data",
            "Lyon",
        )
        assert session.scalars(select(Apparition)).one().texte == ANNONCE


def test_un_champ_saisi_n_est_jamais_ecrase_par_l_extraction(monter, engine):
    reponse = monter(ExtracteurSimule(COMPLETE)).post(
        "/api/offres", json={"texte": ANNONCE, "entreprise": "Brasserie SAS", "ville": "Nantes"}
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie SAS",
            "Ingénieur data",
            "Nantes",
        )


def test_l_extraction_n_est_pas_appelee_quand_l_entreprise_et_le_titre_sont_saisis(monter):
    extracteur = ExtracteurSimule(COMPLETE)

    reponse = monter(extracteur).post(
        "/api/offres", json={"texte": ANNONCE, "entreprise": "Acme", "titre": "Data Engineer"}
    )

    assert reponse.status_code == 201
    assert extracteur.textes == []


def test_une_offre_deja_connue_par_son_url_n_appelle_pas_l_extraction(monter, compter):
    client = monter(ExtracteurSimule(COMPLETE))
    client.post("/api/offres", json={"url": URL, "entreprise": "Acme", "titre": "Data Engineer"})
    extracteur = ExtracteurSimule(ExtractionEchouee("ne doit pas être appelé"))
    pages = PagesSimulees()
    client.app.state.extracteur, client.app.state.pages = extracteur, pages

    reponse = client.post("/api/offres", json={"url": URL})

    assert reponse.status_code == 200
    assert extracteur.textes == [] and pages.urls == []
    assert compter(OffreCanonique) == 1


def test_les_champs_extraits_passent_par_la_deduplication(monter, compter):
    client = monter(ExtracteurSimule(COMPLETE))
    premiere = client.post(
        "/api/offres",
        json={
            "texte": "autre texte",
            "entreprise": "Brasserie Numérique",
            "titre": "Ingénieur Data",
            "ville": "Lyon",
        },
    )

    seconde = client.post("/api/offres", json={"texte": ANNONCE})

    assert seconde.status_code == 200
    assert seconde.json()["offre_id"] == premiere.json()["offre_id"]
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 2


def test_sans_entreprise_ni_titre_extraits_la_reponse_est_422_et_nomme_les_champs(monter, compter):
    reponse = monter(ExtracteurSimule(OffreExtraite(ville="Lyon"))).post(
        "/api/offres", json={"texte": "Bonjour"}
    )

    assert reponse.status_code == 422
    detail = reponse.json()["detail"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert "entreprise" in detail["message"]
    assert compter(OffreCanonique) == 0


def test_seul_le_champ_encore_manquant_est_nomme(monter):
    reponse = monter(ExtracteurSimule(OffreExtraite(titre="Ingénieur data"))).post(
        "/api/offres", json={"texte": "Bonjour"}
    )

    assert reponse.status_code == 422
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise"]


def test_un_echec_de_l_extraction_donne_422_et_nomme_les_champs_a_saisir(monter, compter):
    reponse = monter(ExtracteurSimule(ExtractionEchouee("sortie invalide"))).post(
        "/api/offres", json={"texte": "Bonjour", "titre": "Ingénieur data"}
    )

    assert reponse.status_code == 422
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise"]
    assert compter(OffreCanonique) == 0


def test_une_url_inconnue_est_recuperee_puis_extraite(monter, engine):
    extracteur = ExtracteurSimule(COMPLETE)
    pages = PagesSimulees("Page : Ingénieur data chez Brasserie Numérique")

    reponse = monter(extracteur, pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 201
    assert pages.urls == [URL]
    assert extracteur.textes == ["Page : Ingénieur data chez Brasserie Numérique"]
    with Session(engine) as session:
        apparition = session.scalars(select(Apparition)).one()
        assert apparition.url == URL
        assert apparition.texte == "Le texte de l'Offre, nettoyé."


def test_une_erreur_reseau_donne_502_avec_un_message_explicite(monter, compter):
    pages = PagesSimulees(PageInaccessible("Le délai est dépassé en lisant la page de exemple."))

    reponse = monter(ExtracteurSimule(COMPLETE), pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 502
    detail = reponse.json()["detail"]
    assert "délai" in detail["message"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert compter(OffreCanonique) == 0


def test_une_candidature_a_la_main_depuis_un_texte_extrait_l_offre(monter, engine):
    reponse = monter(ExtracteurSimule(COMPLETE)).post("/api/candidatures", json={"texte": ANNONCE})

    assert reponse.status_code == 201
    with Session(engine) as session:
        assert session.scalars(select(OffreCanonique)).one().titre == "Ingénieur data"


def test_une_candidature_a_la_main_sans_champs_extractibles_donne_422(monter):
    reponse = monter(ExtracteurSimule(OffreExtraite())).post("/api/candidatures", json={"url": URL})

    assert reponse.status_code == 422
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise", "titre"]


def test_une_erreur_reseau_sur_une_candidature_donne_502(monter):
    reponse = monter(
        ExtracteurSimule(COMPLETE), PagesSimulees(PageInaccessible("injoignable"))
    ).post("/api/candidatures", json={"url": URL})

    assert reponse.status_code == 502
