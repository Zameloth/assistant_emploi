"""API de création d'une Candidature : depuis « Je postule » sur une Offre, ou à la main (URL ou
texte collé). Une seule Candidature par Offre."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.cache import lire_candidature, mettre_a_jour_cache

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, depot):
    client = client_web(
        depot=depot, horloge=HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS))
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


@pytest.fixture
def offre_id(session) -> int:
    resultat = enregistrer_offre(
        session,
        source="Welcome to the Jungle",
        entreprise="Pixelia",
        titre="Ingénieur Machine Learning",
        ville="Paris",
        url="https://jobs.lever.co/pixelia/0000-ingenieur-ml",
        vue_le=datetime(2026, 12, 1, tzinfo=UTC),
    )
    session.commit()
    return resultat.offre.id


def test_je_postule_cree_la_candidature_en_preparation_dans_le_depot(
    client, depot, engine, offre_id
):
    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})

    assert reponse.status_code == 201
    assert reponse.json() == {"dossier": "Pixelia_2026-12-03", "offre_id": offre_id}
    suivi = depot.suivi("Pixelia_2026-12-03")
    assert suivi.etat == "en_preparation"
    assert (suivi.offre.entreprise, suivi.offre.intitule, suivi.offre.source) == (
        "Pixelia",
        "Ingénieur Machine Learning",
        "Welcome to the Jungle",
    )
    assert str(suivi.offre.url) == "https://jobs.lever.co/pixelia/0000-ingenieur-ml"
    with Session(engine) as session:
        assert lire_candidature(session, "Pixelia_2026-12-03").offre_id == offre_id


def test_une_seconde_candidature_pour_la_meme_offre_est_refusee(client, depot, offre_id):
    client.post("/api/candidatures", json={"offre_id": offre_id})

    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})

    assert reponse.status_code == 409
    assert "Pixelia_2026-12-03" in reponse.json()["detail"]
    assert [d for d in depot.suivis() if d.startswith("Pixelia")] == ["Pixelia_2026-12-03"]


def test_je_postule_sur_une_offre_inconnue_est_refuse(client, depot):
    reponse = client.post("/api/candidatures", json={"offre_id": 999})

    assert reponse.status_code == 404
    assert len(depot.suivis()) == 2


def test_une_candidature_a_la_main_depuis_un_texte_colle_cree_aussi_l_offre(
    client, depot, engine, compter
):
    reponse = client.post(
        "/api/candidatures",
        json={
            "texte": "Rhône IA recrute un ingénieur IA à Lyon.",
            "entreprise": "Rhône IA",
            "titre": "Ingénieur IA",
            "ville": "Lyon",
        },
    )

    assert reponse.status_code == 201
    assert reponse.json()["dossier"] == "Rhone-IA_2026-12-03"
    assert compter(OffreCanonique) == 1
    suivi = depot.suivi("Rhone-IA_2026-12-03")
    assert (suivi.offre.entreprise, suivi.offre.source, suivi.offre.url) == (
        "Rhône IA",
        "manuel",
        None,
    )
    with Session(engine) as session:
        assert (
            lire_candidature(session, "Rhone-IA_2026-12-03").offre_id
            == (reponse.json()["offre_id"])
        )


def test_une_candidature_a_la_main_sur_l_url_d_une_offre_deja_candidatee_est_refusee(
    client, offre_id, compter
):
    client.post("/api/candidatures", json={"offre_id": offre_id})

    reponse = client.post(
        "/api/candidatures", json={"url": "https://jobs.lever.co/pixelia/0000-ingenieur-ml"}
    )

    assert reponse.status_code == 409
    assert compter(OffreCanonique) == 1


@pytest.mark.parametrize(
    "corps",
    [{}, {"entreprise": "Pixelia", "titre": "ML"}, {"offre_id": 1, "texte": "Annonce"}],
)
def test_une_candidature_exige_une_offre_ou_une_url_ou_un_texte(client, corps):
    assert client.post("/api/candidatures", json=corps).status_code == 422


def test_le_passage_du_worker_garde_le_rattachement_de_la_candidature_a_son_offre(
    client, depot, engine, offre_id
):
    client.post("/api/candidatures", json={"offre_id": offre_id})

    mettre_a_jour_cache(depot, engine)

    with Session(engine) as session:
        candidature = lire_candidature(session, "Pixelia_2026-12-03")
    assert (candidature.etat, candidature.offre_id) == ("en_preparation", offre_id)
