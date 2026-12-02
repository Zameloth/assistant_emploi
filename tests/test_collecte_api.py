import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.api import get_session
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.web.app import create_app


@pytest.fixture
def client(engine):
    app = create_app()

    def session_de_test():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_de_test
    return TestClient(app)


def compter(engine, modele) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(modele))


def test_creer_une_offre_depuis_une_url_inconnue(client, engine):
    reponse = client.post(
        "/offres",
        json={
            "url": "https://jobs.lever.co/acme/5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
            "entreprise": "Acme",
            "titre": "Data Engineer",
        },
    )

    assert reponse.status_code == 201
    assert reponse.json()["creee"] is True
    assert compter(engine, OffreCanonique) == 1
    assert compter(engine, Apparition) == 1


def test_une_url_deja_connue_ajoute_une_apparition_au_lieu_dun_doublon(client, engine):
    url = "https://www.linkedin.com/jobs/view/3912345678/"
    premiere = client.post(
        "/offres", json={"url": url, "entreprise": "Acme", "titre": "Data Engineer"}
    )

    seconde = client.post("/offres", json={"url": url + "?trk=copie"})

    assert seconde.status_code == 200
    assert seconde.json()["creee"] is False
    assert seconde.json()["offre_id"] == premiere.json()["offre_id"]
    assert compter(engine, OffreCanonique) == 1
    assert compter(engine, Apparition) == 2


def test_creer_une_offre_depuis_un_texte_colle(client, engine):
    reponse = client.post(
        "/offres",
        json={
            "texte": "Acme recrute un Data Engineer à Paris. Python, SQL.",
            "entreprise": "Acme",
            "titre": "Data Engineer",
            "ville": "Paris",
        },
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        apparition = session.scalars(select(Apparition)).one()
        assert apparition.source == "manuel"
        assert apparition.texte.startswith("Acme recrute")


def test_une_offre_inconnue_sans_titre_est_refusee(client, engine):
    reponse = client.post("/offres", json={"url": "https://www.example.com/careers/1"})

    assert reponse.status_code == 422
    assert compter(engine, OffreCanonique) == 0


def test_ni_url_ni_texte_est_refuse(client):
    reponse = client.post("/offres", json={"entreprise": "Acme", "titre": "Data Engineer"})

    assert reponse.status_code == 422
