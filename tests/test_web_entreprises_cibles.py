"""La fiche de l'Offre dit si son lien révèle une Entreprise cible, et propose de l'en retirer :
le geste retire l'entreprise de `entreprises_cibles.yaml` par un commit du service Dépôt."""

import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.port import EcrituresBloquees
from assistant_emploi.horloge import PARIS, HorlogeReglable

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
URL_LUMEN = "https://job-boards.greenhouse.io/lumenanalytics/jobs/4011111111"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, depot):
    client = client_web(
        job_queue=App(connector=InMemoryConnector()),
        depot=depot,
        horloge=HorlogeReglable(datetime(2026, 12, 7, 9, tzinfo=PARIS)),
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


@pytest.fixture
def suivie(engine, depot):
    """Un polling est passé : Lumen Analytics (Greenhouse) a son état d'Entreprise cible."""
    board = "https://boards-api.greenhouse.io/v1/boards/lumenanalytics/jobs?content=true"
    poller_entreprises_cibles(
        depot,
        engine,
        ClientEnregistre({board: Reponse(200, {"jobs": []})}),
        HorlogeReglable(datetime(2026, 12, 7, 8, tzinfo=PARIS)),
    )


def _dernier_message(tmp_path) -> str:
    return subprocess.run(
        ["git", "log", "-1", "--format=%s", "main"],
        cwd=tmp_path / "depot" / "distant.git",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_la_fiche_nomme_l_entreprise_cible_que_le_lien_de_l_offre_revele(
    client, evaluer, suivie, depot, monkeypatch
):
    def lent():
        raise AssertionError("la fiche ne lit pas le service Dépôt")

    monkeypatch.setattr(depot, "entreprises_cibles", lent)
    cible = evaluer("Lumen Analytics", url=URL_LUMEN)
    ailleurs = evaluer("Pixelia")  # lien sans ATS

    assert client.get(f"/api/offres/{cible}").json()["entreprise_cible"] == "Lumen Analytics"
    assert client.get(f"/api/offres/{ailleurs}").json()["entreprise_cible"] is None


def test_retirer_des_entreprises_cibles_commite_le_retrait(
    client, evaluer, depot, tmp_path, suivie
):
    offre = evaluer("Lumen Analytics", url=URL_LUMEN)

    reponse = client.post(f"/api/offres/{offre}/retirer-des-entreprises-cibles")

    assert reponse.status_code == 204
    assert "Lumen Analytics" not in [e.nom for e in depot.entreprises_cibles()]
    assert _dernier_message(tmp_path) == "Entreprises cibles : retrait de Lumen Analytics"
    assert client.get(f"/api/offres/{offre}").json()["entreprise_cible"] is None


def test_retirer_une_offre_sans_entreprise_cible_est_refuse(client, evaluer):
    offre = evaluer("Pixelia")

    assert client.post(f"/api/offres/{offre}/retirer-des-entreprises-cibles").status_code == 409
    assert client.post("/api/offres/999/retirer-des-entreprises-cibles").status_code == 404


def test_un_retrait_que_le_depot_refuse_ne_change_rien(client, evaluer, depot, suivie, monkeypatch):
    def bloque(ats, slug):
        raise EcrituresBloquees("assistant/conflit-abc1234")

    monkeypatch.setattr(depot, "retirer_entreprise_cible", bloque)
    offre = evaluer("Lumen Analytics", url=URL_LUMEN)

    assert client.post(f"/api/offres/{offre}/retirer-des-entreprises-cibles").status_code == 503
    assert client.get(f"/api/offres/{offre}").json()["entreprise_cible"] == "Lumen Analytics"
