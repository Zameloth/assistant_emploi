"""Le geste « Ouvrir l'Offre dans le navigateur supervisé » de la vue Envoi (#64) : l'API met
l'ordre dans la file `navigateur`, que le `pilote` consomme."""

import datetime as dt
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"
ATELIER = "Atelier-Quantique_2026-11-03"
URL_ATELIER = "https://jobs.eu.lever.co/atelier-quantique/0000-ingenieur-ml-junior"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def file_de_travaux() -> InMemoryConnector:
    return InMemoryConnector()


@pytest.fixture
def client(engine, client_web, depot, file_de_travaux):
    client = client_web(depot=depot, job_queue=App(connector=file_de_travaux))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


def _ordres(file_de_travaux: InMemoryConnector) -> list[tuple[str, str, dict]]:
    return [(j["task_name"], j["queue_name"], j["args"]) for j in file_de_travaux.jobs.values()]


def test_ouvrir_l_offre_met_l_ordre_dans_la_file_du_navigateur_supervise(client, file_de_travaux):
    reponse = client.post(f"/api/candidatures/{ATELIER}/envoi/navigateur")

    assert reponse.status_code == 202, reponse.text
    assert _ordres(file_de_travaux) == [
        (
            "navigateur.ouvrir_offre",
            "navigateur",
            {
                "url": URL_ATELIER,
                "dossier": ATELIER,
                "onglet": None,
            },
        )
    ]


def test_un_second_geste_pendant_l_attente_n_ajoute_pas_d_ordre(client, file_de_travaux):
    client.post(f"/api/candidatures/{ATELIER}/envoi/navigateur")
    reponse = client.post(f"/api/candidatures/{ATELIER}/envoi/navigateur")

    assert reponse.status_code == 202
    assert len(_ordres(file_de_travaux)) == 1


def test_une_candidature_inconnue_est_refusee(client, file_de_travaux):
    reponse = client.post("/api/candidatures/Inconnue_2026-01-01/envoi/navigateur")

    assert reponse.status_code == 404
    assert _ordres(file_de_travaux) == []


def test_une_offre_sans_lien_ne_donne_aucun_ordre(client, depot, file_de_travaux):
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Ingénieur ML", entreprise="Pixelia", url=None, source="LinkedIn"
            ),
            date=dt.date(2026, 12, 1),
        )
    )

    reponse = client.post(f"/api/candidatures/{dossier}/envoi/navigateur")

    assert reponse.status_code == 409
    assert _ordres(file_de_travaux) == []
