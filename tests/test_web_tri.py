"""API de l'onglet Tri et de la fiche de l'Offre : la pile, les trois gestes, les Labels du
live set."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, depot):
    client = client_web(
        job_queue=App(connector=InMemoryConnector()),
        depot=depot,
        horloge=HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)),
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


def test_la_pile_presente_les_offres_evaluees_sans_decision_avec_leur_adequation(client, evaluer):
    offre_id = evaluer("Pixelia")

    reponse = client.get("/api/tri")

    assert reponse.status_code == 200
    [offre] = reponse.json()["pile"]
    assert offre["id"] == offre_id
    assert (offre["entreprise"], offre["titre"], offre["ville"]) == (
        "Pixelia",
        "Ingénieur data",
        "Paris",
    )
    assert offre["url"] == "https://example.com/pixelia/1"
    assert offre["texte"] == "Nous cherchons un ingénieur data. Python, SQL."
    adequation = offre["adequation"]
    assert (adequation["score"], adequation["verdict"], adequation["alerte_immediate"]) == (
        72.0,
        "postuler",
        False,
    )
    assert adequation["synthese"] == "Un poste de data chez Pixelia."
    assert adequation["criteres"][0]["citations_offre"] == ["Python, SQL"]


def test_les_alertes_immediates_viennent_en_tete_puis_les_meilleurs_scores(client, evaluer):
    moyenne = evaluer("Cobaltix", score=60.0)
    alerte = evaluer("Brumeval", score=81.0, alerte=True)
    bonne = evaluer("Pixelia", score=85.0)

    pile = client.get("/api/tri").json()["pile"]

    assert [o["id"] for o in pile] == [alerte, bonne, moyenne]


def test_les_offres_a_passer_ou_eliminees_sont_seulement_comptees(client, evaluer):
    a_trier = evaluer("Pixelia")
    evaluer("Cobaltix", verdict="passer", score=30.0)
    evaluer("Brumeval", eliminee=True)
    evaluer("Ondalis", eliminee=True)

    tri = client.get("/api/tri").json()

    assert [o["id"] for o in tri["pile"]] == [a_trier]
    assert (tri["nb_passer"], tri["nb_eliminees"]) == (1, 2)


def test_la_fiche_de_l_offre_montre_son_adequation_sans_decision_ni_label(client, evaluer):
    offre_id = evaluer("Pixelia")

    reponse = client.get(f"/api/offres/{offre_id}")

    assert reponse.status_code == 200
    fiche = reponse.json()
    assert (fiche["id"], fiche["entreprise"]) == (offre_id, "Pixelia")
    assert fiche["etat_adequation"] == "terminee"
    assert fiche["adequation"]["verdict"] == "postuler"
    assert (fiche["decision"], fiche["label"], fiche["dossier"]) == (None, None, None)


def test_la_fiche_d_une_offre_sans_adequation_terminee_montre_ou_en_est_l_adequation(
    client, session, evaluer
):
    sans_adequation = enregistrer_offre(
        session,
        entreprise="Cobaltix",
        titre="Analyste",
        texte="Analyste data, CDI.",
        vue_le=datetime(2026, 12, 1, tzinfo=UTC),
    ).offre.id
    session.commit()
    en_cours = evaluer("Pixelia", etape="pre_tri_fait")

    absente = client.get(f"/api/offres/{sans_adequation}").json()
    a_finir = client.get(f"/api/offres/{en_cours}").json()

    assert (absente["etat_adequation"], absente["adequation"]) == ("absente", None)
    assert absente["texte"] == "Analyste data, CDI."
    assert (a_finir["etat_adequation"], a_finir["adequation"]) == ("en_cours", None)


def test_la_fiche_d_une_offre_inconnue_est_introuvable(client):
    reponse = client.get("/api/offres/999")

    assert reponse.status_code == 404
    assert reponse.json() == {"detail": "Offre inconnue"}


def test_pas_interesse_ecarte_l_offre_et_ecrit_un_label_no_go_avec_son_motif(client, evaluer):
    offre_id = evaluer("Pixelia")

    reponse = client.post(
        f"/api/offres/{offre_id}/ecarter", json={"motif": "lieu", "note": "trop loin"}
    )

    assert reponse.status_code == 204
    assert client.get("/api/tri").json()["pile"] == []
    fiche = client.get(f"/api/offres/{offre_id}").json()
    assert fiche["decision"] == "ecartee"
    assert fiche["label"] == {"valeur": "no_go", "motif": "lieu", "note": "trop loin"}


def test_une_note_seule_vaut_motif_autre(client, evaluer):
    offre_id = evaluer("Pixelia")

    client.post(f"/api/offres/{offre_id}/ecarter", json={"note": "ESN"})

    assert client.get(f"/api/offres/{offre_id}").json()["label"] == {
        "valeur": "no_go",
        "motif": "autre",
        "note": "ESN",
    }


def test_un_motif_hors_des_criteres_eliminatoires_est_refuse(client, evaluer):
    offre_id = evaluer("Pixelia")

    assert client.post(f"/api/offres/{offre_id}/ecarter", json={"motif": "x"}).status_code == 422


def test_le_motif_de_pas_interesse_est_facultatif(client, evaluer):
    offre_id = evaluer("Pixelia")

    assert client.post(f"/api/offres/{offre_id}/ecarter", json={}).status_code == 204

    assert client.get(f"/api/offres/{offre_id}").json()["label"] == {
        "valeur": "no_go",
        "motif": None,
        "note": None,
    }


def test_je_vois_plus_tard_range_l_offre_dans_plus_tard_sans_label(client, evaluer):
    offre_id = evaluer("Pixelia")
    autre = evaluer("Cobaltix")

    reponse = client.post(f"/api/offres/{offre_id}/plus-tard")

    assert reponse.status_code == 204
    tri = client.get("/api/tri").json()
    assert [o["id"] for o in tri["pile"]] == [autre]
    assert [o["id"] for o in tri["plus_tard"]] == [offre_id]
    fiche = client.get(f"/api/offres/{offre_id}").json()
    assert (fiche["decision"], fiche["label"]) == ("plus_tard", None)


def test_un_geste_sur_une_offre_inconnue_est_refuse(client):
    assert client.post("/api/offres/999/plus-tard").status_code == 404
    assert client.post("/api/offres/999/ecarter", json={}).status_code == 404


def test_je_postule_cree_la_candidature_et_ecrit_un_label_go(client, depot, evaluer):
    offre_id = evaluer("Pixelia")

    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})

    assert reponse.status_code == 201
    assert depot.suivi("Pixelia_2026-12-03").etat == "en_preparation"
    assert client.get("/api/tri").json()["pile"] == []
    fiche = client.get(f"/api/offres/{offre_id}").json()
    assert fiche["decision"] == "postulee"
    assert fiche["label"] == {"valeur": "go", "motif": None, "note": None}
    assert fiche["dossier"] == "Pixelia_2026-12-03"


def test_une_candidature_a_la_main_n_ecrit_aucun_label(client, evaluer):
    offre_id = evaluer("Cobaltix")

    reponse = client.post(
        "/api/candidatures",
        json={"url": "https://example.com/cobaltix/1", "entreprise": "Cobaltix", "titre": "x"},
    )

    assert reponse.json()["offre_id"] == offre_id
    assert client.get(f"/api/offres/{offre_id}").json()["label"] is None
    assert client.get("/api/tri").json()["pile"] == []  # elle a sa Candidature
