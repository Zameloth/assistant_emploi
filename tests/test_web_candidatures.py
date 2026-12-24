"""API de création d'une Candidature : depuis « Je postule » sur une Offre, ou à la main (URL ou
texte collé). Une seule Candidature par Offre."""

import datetime as dt
from datetime import UTC, datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import (
    CandidatureInconnue,
    EcritureRefusee,
    EcrituresBloquees,
    NouvelleCandidature,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.redaction.dossier import lire_dossier
from assistant_emploi.suivi.cache import lire_candidature, mettre_a_jour_cache, reconstruire_cache
from assistant_emploi.suivi.models import CandidatureEnCache
from assistant_emploi.travaux import (
    NOM_TRAVAIL_ADEQUATION,
    NOM_TRAVAIL_GENERATION_DOSSIER,
    NOM_TRAVAIL_PRECHARGEMENT_QUESTIONS,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


class ConnecteurEnPanne(InMemoryConnector):
    """Une file de travaux injoignable."""

    async def execute_query_one_async(self, query, **arguments):
        raise ConnectionError("file de travaux injoignable")

    async def execute_query_all_async(self, query, **arguments):
        raise ConnectionError("file de travaux injoignable")


@pytest.fixture
def connecteur():
    return InMemoryConnector()


@pytest.fixture
def client(engine, client_web, depot, connecteur):
    client = client_web(
        job_queue=App(connector=connecteur),
        depot=depot,
        horloge=HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)),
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


def test_une_seule_candidature_par_offre_survit_a_la_reconstruction_du_cache(
    client, depot, engine, offre_id
):
    client.post("/api/candidatures", json={"offre_id": offre_id})

    reconstruire_cache(depot, engine)

    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})
    assert reponse.status_code == 409
    with Session(engine) as session:
        assert lire_candidature(session, "Pixelia_2026-12-03").offre_id == offre_id


def test_une_candidature_creee_par_theo_avec_l_url_d_une_offre_connue_y_est_rattachee(
    client, depot, engine, offre_id
):
    # L'utilisateur crée lui-même le dossier, sans passer par l'API ; l'URL porte un paramètre de
    # suivi.
    depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Ingénieur Machine Learning",
                entreprise="Pixelia",
                url="https://jobs.lever.co/pixelia/0000-ingenieur-ml?utm_source=linkedin",
                source="LinkedIn",
            ),
            date=dt.date(2026, 11, 30),
        )
    )

    mettre_a_jour_cache(depot, engine)

    with Session(engine) as session:
        assert lire_candidature(session, "Pixelia_2026-11-30").offre_id == offre_id
    assert client.post("/api/candidatures", json={"offre_id": offre_id}).status_code == 409


class _DepotConcurrence:
    """Le Dépôt, pendant l'écriture duquel une autre requête inscrit la même Offre."""

    def __init__(self, depot, engine, offre_id) -> None:
        self._depot, self._engine, self._offre_id = depot, engine, offre_id

    def __getattr__(self, nom):
        return getattr(self._depot, nom)

    def creer_candidature(self, nouvelle):
        with Session(self._engine) as autre, autre.begin():
            autre.add(
                CandidatureEnCache(
                    dossier="Pixelia_2026-12-02",
                    offre_id=self._offre_id,
                    etat="en_preparation",
                    entreprise="Pixelia",
                    entreprise_normalisee="pixelia",
                    intitule="Ingénieur Machine Learning",
                )
            )
        return self._depot.creer_candidature(nouvelle)


def test_une_candidature_concurrente_pour_la_meme_offre_donne_409_et_pas_500(
    client, depot, engine, offre_id
):
    client.app.state.depot = _DepotConcurrence(depot, engine, offre_id)

    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})

    assert reponse.status_code == 409


class _DepotEnErreur:
    def __init__(self, erreur: Exception) -> None:
        self._erreur = erreur

    def creer_candidature(self, nouvelle):
        raise self._erreur


@pytest.mark.parametrize(
    ("erreur", "statut"),
    [
        (EcrituresBloquees("assistant/conflit-abc1234"), 503),
        (EcritureRefusee("refusée"), 409),
        (CandidatureInconnue("Pixelia_2026-12-03"), 404),
    ],
)
def test_une_erreur_du_depot_est_traduite_en_statut_http(client, offre_id, compter, erreur, statut):
    client.app.state.depot = _DepotEnErreur(erreur)

    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})

    assert reponse.status_code == statut
    assert compter(CandidatureEnCache) == 0


def test_je_postule_met_en_file_l_adequation_la_generation_du_dossier_et_ses_questions(
    client, connecteur, offre_id
):
    client.post("/api/candidatures", json={"offre_id": offre_id})

    assert [(j["task_name"], j["args"]) for j in connecteur.jobs.values()] == [
        (NOM_TRAVAIL_ADEQUATION, {"offre_id": offre_id}),
        (NOM_TRAVAIL_GENERATION_DOSSIER, {"dossier": "Pixelia_2026-12-03"}),
        (NOM_TRAVAIL_PRECHARGEMENT_QUESTIONS, {"dossier": "Pixelia_2026-12-03"}),
    ]


def test_je_postule_horodate_le_depart_du_slo_de_generation_du_dossier(client, engine, offre_id):
    client.post("/api/candidatures", json={"offre_id": offre_id})

    with Session(engine) as session:
        dossier = lire_dossier(session, "Pixelia_2026-12-03")
    assert dossier.statut == "en_attente"
    assert dossier.offre_id == offre_id
    assert dossier.je_postule_le == datetime(2026, 12, 3, 9, tzinfo=PARIS)


@pytest.mark.parametrize("connecteur", [ConnecteurEnPanne()])
def test_une_file_de_travaux_en_panne_n_empeche_pas_la_candidature(client, depot, offre_id):
    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})

    assert reponse.status_code == 201
    assert depot.suivi("Pixelia_2026-12-03").etat == "en_preparation"
