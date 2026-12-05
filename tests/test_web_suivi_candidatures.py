"""API de l'onglet Candidatures : le pipeline (liste par état, Suggestions en attente) et le journal
d'une Candidature."""

import datetime as dt
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature, Transition
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.cache import mettre_a_jour_cache
from assistant_emploi.suivi.models import SuggestionEnBase

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS))


def _creer(depot, entreprise: str, jour: dt.date) -> str:
    return depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Data Analyst",
                entreprise=entreprise,
                url=f"https://example.com/{entreprise.lower()}/1",
                source="LinkedIn",
            ),
            date=jour,
        )
    )


def _envoyer(depot, dossier: str, jour: dt.date) -> None:
    depot.appliquer_transition(dossier, Transition(vers="prete", date=jour))
    depot.appliquer_transition(
        dossier,
        Transition(vers="envoyee", date=jour, envoi=Envoi(date=jour, source="LinkedIn")),
    )


@pytest.fixture
def depot(tmp_path):
    depot = depot_factice(PERSONA, tmp_path / "depot")
    _envoyer(depot, _creer(depot, "Brumeval", dt.date(2026, 11, 1)), dt.date(2026, 11, 2))
    _creer(depot, "Cobaltix", dt.date(2026, 11, 20))
    return depot


@pytest.fixture
def client(engine, client_web, depot):
    mettre_a_jour_cache(depot, engine)
    client = client_web(depot=depot, horloge=HORLOGE)

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


@pytest.fixture
def suggerer(engine):
    def _suggerer(dossier: str, type_: str = "sans_reponse", statut: str = "en_attente") -> int:
        with Session(engine) as session, session.begin():
            ligne = SuggestionEnBase(
                dossier=dossier, type=type_, statut=statut, creee_le=HORLOGE.maintenant()
            )
            session.add(ligne)
            session.flush()
            return ligne.id

    return _suggerer


def test_le_pipeline_liste_les_candidatures_avec_leur_etat(client):
    reponse = client.get("/api/candidatures")

    assert reponse.status_code == 200
    par_dossier = {c["dossier"]: c for c in reponse.json()}
    assert {"Brumeval_2026-11-01", "Cobaltix_2026-11-20"} <= set(par_dossier)
    brumeval = par_dossier["Brumeval_2026-11-01"]
    assert (brumeval["etat"], brumeval["entreprise"], brumeval["intitule"]) == (
        "envoyee",
        "Brumeval",
        "Data Analyst",
    )
    assert brumeval["envoyee_le"] == "2026-11-02"
    assert par_dossier["Cobaltix_2026-11-20"]["etat"] == "en_preparation"


def test_une_candidature_a_son_issue_n_est_plus_ouverte_aux_questions_de_formulaire(client, depot):
    client.post("/api/candidatures/Cobaltix_2026-11-20/abandon")

    par_dossier = {c["dossier"]: c for c in client.get("/api/candidatures").json()}

    assert par_dossier["Brumeval_2026-11-01"]["ouvert"] is True
    assert par_dossier["Cobaltix_2026-11-20"]["ouvert"] is False


def test_chaque_candidature_porte_ses_suggestions_en_attente(client, suggerer):
    en_attente = suggerer("Brumeval_2026-11-01", "relance")
    suggerer("Brumeval_2026-11-01", "abandon", statut="ecartee")

    par_dossier = {c["dossier"]: c for c in client.get("/api/candidatures").json()}

    assert par_dossier["Brumeval_2026-11-01"]["suggestions_en_attente"] == [
        {"id": en_attente, "type": "relance"}
    ]
    assert par_dossier["Cobaltix_2026-11-20"]["suggestions_en_attente"] == []


def test_le_journal_d_une_candidature_vient_de_son_suivi(client, depot, suggerer):
    depot.ajouter_evenement(
        "Brumeval_2026-11-01",
        Evenement(date=dt.date(2026, 11, 9), type="relance", note="Mail au recruteur"),
    )
    action = suggerer("Brumeval_2026-11-01", "sans_reponse")
    suggerer("Cobaltix_2026-11-20", "abandon")

    reponse = client.get("/api/candidatures/Brumeval_2026-11-01")

    assert reponse.status_code == 200
    detail = reponse.json()
    assert (detail["etat"], detail["entreprise"]) == ("envoyee", "Brumeval")
    types = [e["type"] for e in detail["journal"]]
    assert types[-1] == "relance"
    assert detail["journal"][-1]["note"] == "Mail au recruteur"
    assert detail["suggestions_en_attente"] == [{"id": action, "type": "sans_reponse"}]


def test_le_journal_d_une_candidature_inconnue_est_introuvable(client):
    assert client.get("/api/candidatures/Inconnue_2026-01-01").status_code == 404
