from datetime import UTC, datetime, timedelta

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.extraction import OffreExtraite
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.travaux import NOM_TRAVAIL_ADEQUATION


@pytest.fixture
def connecteur():
    return InMemoryConnector()


class ExtracteurSansRien:
    """Ces tests portent sur la saisie à la main : l'extraction ne trouve jamais rien."""

    async def extraire(self, texte: str) -> OffreExtraite:
        return OffreExtraite()


class PageVide:
    async def recuperer(self, url: str) -> str:
        return ""


@pytest.fixture
def client(engine, client_web, connecteur):
    client = client_web(
        job_queue=App(connector=connecteur), extracteur=ExtracteurSansRien(), pages=PageVide()
    )
    app = client.app

    def session_de_test():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_de_test
    return client


def test_creer_une_offre_depuis_une_url_inconnue(client, engine, compter):
    response = client.post(
        "/api/offres",
        json={
            "url": "https://jobs.lever.co/acme/5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
            "entreprise": "Acme",
            "titre": "Data Engineer",
        },
    )

    assert response.status_code == 201
    assert response.json()["creee"] is True
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 1


def test_une_url_deja_connue_ajoute_une_apparition_au_lieu_dun_doublon(client, engine, compter):
    url = "https://www.linkedin.com/jobs/view/3912345678/"
    first = client.post(
        "/api/offres", json={"url": url, "entreprise": "Acme", "titre": "Data Engineer"}
    )

    seconde = client.post("/api/offres", json={"url": url + "?trk=copie"})

    assert seconde.status_code == 200
    assert seconde.json()["creee"] is False
    assert seconde.json()["offre_id"] == first.json()["offre_id"]
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 2


def test_creer_une_offre_depuis_un_texte_colle(client, engine, compter):
    response = client.post(
        "/api/offres",
        json={
            "texte": "Acme recrute un Data Engineer à Paris. Python, SQL.",
            "entreprise": "Acme",
            "titre": "Data Engineer",
            "ville": "Paris",
        },
    )

    assert response.status_code == 201
    with Session(engine) as session:
        apparition = session.scalars(select(Apparition)).one()
        assert apparition.source == "manuel"
        assert apparition.texte.startswith("Acme recrute")


def test_une_offre_inconnue_sans_titre_est_refusee(client, engine, compter):
    response = client.post("/api/offres", json={"url": "https://www.example.com/careers/1"})

    assert response.status_code == 422
    assert compter(OffreCanonique) == 0


def test_ni_url_ni_texte_est_refuse(client):
    response = client.post("/api/offres", json={"entreprise": "Acme", "titre": "Data Engineer"})

    assert response.status_code == 422


@pytest.mark.parametrize(("fenetre_jours", "status"), [(30, 201), (45, 200)])
def test_lapi_applique_la_fenetre_configuree(client, session, fenetre_jours, status):
    enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        vue_le=datetime.now(UTC) - timedelta(days=40),
    )
    session.commit()
    client.app.state.settings = client.app.state.settings.model_copy(
        update={"fenetre_deduplication_jours": fenetre_jours}
    )

    response = client.post(
        "/api/offres",
        json={"texte": "Annonce", "entreprise": "Acme", "titre": "Data Engineer", "ville": "Paris"},
    )

    assert response.status_code == status


def test_une_offre_creee_a_la_main_est_mise_en_file_pour_son_adequation(client, connecteur):
    reponse = client.post(
        "/api/offres",
        json={"texte": "Acme recrute un Data Engineer.", "entreprise": "Acme", "titre": "DE"},
    )

    assert reponse.status_code == 201
    assert [(j["task_name"], j["args"]) for j in connecteur.jobs.values()] == [
        (NOM_TRAVAIL_ADEQUATION, {"offre_id": reponse.json()["offre_id"]})
    ]
