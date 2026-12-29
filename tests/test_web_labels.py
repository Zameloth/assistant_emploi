"""API de l'onglet Labels : la labellisation à l'aveugle du golden set et le mode cohérence."""

import datetime as dt
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.golden_set import importer_annonces
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import PARIS, HorlogeReglable

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture
def horloge():
    return HorlogeReglable(dt.datetime(2026, 12, 5, 9, tzinfo=PARIS))


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, depot, horloge):
    with Session(engine) as session, session.begin():
        importer_annonces(session, depot, horloge)
    client = client_web(depot=depot, horloge=horloge, job_queue=App(connector=InMemoryConnector()))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


def _par_entreprise(client) -> dict[str, dict]:
    return {o["entreprise"]: o for o in client.get("/api/labels").json()["pile"]}


def test_la_pile_presente_les_offres_a_labelliser_sans_score_ni_verdict(client):
    reponse = client.get("/api/labels")

    assert reponse.status_code == 200
    lumen = _par_entreprise(client)["Lumen Analytics"]
    assert set(lumen) == {
        "id",
        "entreprise",
        "titre",
        "ville",
        "url",
        "texte",
        "texte_partiel",
        "a_l_aveugle",
    }
    assert lumen["titre"] == "Data Scientist junior"
    assert "Lumen Analytics édite une plateforme" in lumen["texte"]
    for interdit in ("score", "verdict", "adequation", "alerte"):
        assert interdit not in reponse.text.lower()


def test_la_stratification_accompagne_la_pile(client):
    stratification = client.get("/api/labels").json()["stratification"]

    assert stratification == {
        "go": 6,
        "no_go": 5,
        "eliminees": 5,
        "no_go_total": 10,
        "avec_pieges": 4,
        "pieges_manquants": [],
        "cible_go": 15,
        "cible_no_go": 15,
        "cible_eliminees": 10,
        "atteinte": False,
    }


def test_un_label_go_ecrit_le_golden_set_et_retire_l_offre_de_la_pile(client, depot):
    lumen = _par_entreprise(client)["Lumen Analytics"]

    reponse = client.post(f"/api/labels/{lumen['id']}", json={"valeur": "go"})

    assert reponse.status_code == 204
    ecrite = next(o for o in depot.golden_set().offres if o.id == "lumen_analytics_2026_10_14")
    assert ecrite.label.valeur == "go"
    donnees = client.get("/api/labels").json()
    assert "Lumen Analytics" not in {o["entreprise"] for o in donnees["pile"]}
    assert donnees["stratification"]["go"] == 7


def test_un_no_go_porte_un_motif_facultatif(client, depot):
    atelier = _par_entreprise(client)["Atelier Quantique"]

    client.post(
        f"/api/labels/{atelier['id']}",
        json={"valeur": "no_go", "motif": "autre", "note": "Trop de déplacements"},
    )

    ecrite = next(o for o in depot.golden_set().offres if o.id == "atelier_quantique_2026_11_03")
    assert (ecrite.label.valeur, ecrite.label.motif, ecrite.label.note) == (
        "no-go",
        "autre",
        "Trop de déplacements",
    )


@pytest.mark.parametrize(
    "corps",
    [
        {"valeur": "go", "motif": "lieu"},
        {"valeur": "no_go", "motif": "autre"},
        {"valeur": "peut-etre"},
    ],
    ids=["motif-sur-un-go", "autre-sans-note", "valeur-inconnue"],
)
def test_un_label_incoherent_est_refuse_sans_rien_ecrire(client, depot, corps):
    lumen = _par_entreprise(client)["Lumen Analytics"]

    reponse = client.post(f"/api/labels/{lumen['id']}", json=corps)

    assert reponse.status_code == 422
    assert all(o.id != "lumen_analytics_2026_10_14" for o in depot.golden_set().offres)


def test_une_offre_inconnue_repond_404(client):
    assert client.post("/api/labels/4242", json={"valeur": "go"}).status_code == 404


def _vieillir(client, horloge, jours: int):
    """Labellise les deux Offres puis avance l'horloge de `jours` jours."""
    for offre in _par_entreprise(client).values():
        client.post(f"/api/labels/{offre['id']}", json={"valeur": "go"})
    horloge.avancer(dt.timedelta(days=jours))


def test_le_mode_coherence_represente_les_offres_sans_leur_label(client, horloge):
    assert client.get("/api/labels/coherence").json()["offres"] == []
    _vieillir(client, horloge, 15)

    donnees = client.get("/api/labels/coherence").json()

    assert sorted(o["entreprise"] for o in donnees["offres"]) == [
        "Atelier Quantique",
        "Lumen Analytics",
    ]
    assert set(donnees["offres"][0]) == {
        "id",
        "entreprise",
        "titre",
        "ville",
        "url",
        "texte",
        "texte_partiel",
        "a_l_aveugle",
    }
    assert donnees["accord"] == {"total": 0, "identiques": 0, "taux": None}


def test_le_label_de_coherence_alimente_l_accord(client, horloge):
    _vieillir(client, horloge, 15)
    offres = client.get("/api/labels/coherence").json()["offres"]

    for offre, valeur in zip(offres, ["go", "no_go"], strict=True):
        assert (
            client.post(f"/api/labels/coherence/{offre['id']}", json={"valeur": valeur}).status_code
            == 204
        )

    donnees = client.get("/api/labels/coherence").json()
    assert donnees["offres"] == []
    assert donnees["accord"] == {"total": 2, "identiques": 1, "taux": 0.5}


def test_une_offre_hors_de_la_selection_de_coherence_repond_404(client):
    lumen = _par_entreprise(client)["Lumen Analytics"]

    reponse = client.post(f"/api/labels/coherence/{lumen['id']}", json={"valeur": "go"})

    assert reponse.status_code == 404


def test_un_second_label_sur_la_meme_offre_repond_409_sans_rien_reecrire(client, depot):
    lumen = _par_entreprise(client)["Lumen Analytics"]
    client.post(f"/api/labels/{lumen['id']}", json={"valeur": "go"})
    avant = next(o for o in depot.golden_set().offres if o.id == "lumen_analytics_2026_10_14")

    reponse = client.post(f"/api/labels/{lumen['id']}", json={"valeur": "no_go"})

    assert reponse.status_code == 409
    apres = next(o for o in depot.golden_set().offres if o.id == "lumen_analytics_2026_10_14")
    assert apres == avant


def test_un_fichier_golden_mal_edite_ne_casse_pas_la_pile_et_est_signale(client, tmp_path):
    (tmp_path / "depot" / "clone" / "evaluation" / "golden_set" / "99_cassee.md").write_text(
        "cassé\n"
    )

    reponse = client.get("/api/labels")

    assert reponse.status_code == 200
    assert reponse.json()["illisibles"] == ["99_cassee"]
    assert reponse.json()["stratification"]["go"] == 6


def test_une_url_refusee_repond_422_lisible(client, engine):
    from assistant_emploi.collecte.models import Apparition

    lumen = _par_entreprise(client)["Lumen Analytics"]
    with Session(engine) as session, session.begin():
        session.scalar(
            select(Apparition).where(Apparition.offre_id == lumen["id"])
        ).url = "pas une url"

    reponse = client.post(f"/api/labels/{lumen['id']}", json={"valeur": "go"})

    assert reponse.status_code == 422
    assert "URL" in reponse.json()["detail"]


def test_un_second_label_de_coherence_repond_409(client, horloge):
    _vieillir(client, horloge, 15)
    [premiere, *_] = client.get("/api/labels/coherence").json()["offres"]
    client.post(f"/api/labels/coherence/{premiere['id']}", json={"valeur": "go"})

    reponse = client.post(f"/api/labels/coherence/{premiere['id']}", json={"valeur": "no_go"})

    assert reponse.status_code == 409


def test_le_label_d_une_offre_d_alerte_remet_son_adequation_en_file_pour_son_entreprise_cible(
    client, evaluer, a_l_aveugle
):
    offre = a_l_aveugle(evaluer("Pixelia"))
    connecteur = client.app.state.job_queue.connector

    assert client.post(f"/api/labels/{offre}", json={"valeur": "go"}).status_code == 204

    assert [(j["task_name"], j["args"]) for j in connecteur.jobs.values()] == [
        ("adequation.evaluer", {"offre_id": offre})
    ]


def test_un_409_d_une_offre_d_alerte_dont_le_fichier_existe_la_devoile(
    client, depot, engine, evaluer, a_l_aveugle
):
    from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle

    offre = a_l_aveugle(evaluer("Pixelia"))
    assert client.post(f"/api/labels/{offre}", json={"valeur": "go"}).status_code == 204
    with Session(engine) as session, session.begin():
        golden = session.get(OffreGolden, offre)
        golden.devoilee_le = None  # le commit après l'écriture du Dépôt s'est perdu

    connecteur = client.app.state.job_queue.connector
    connecteur.jobs.clear()

    assert client.post(f"/api/labels/{offre}", json={"valeur": "go"}).status_code == 409

    with Session(engine) as session:
        assert not est_a_l_aveugle(session, offre)
    # l'Adéquation est remise en file : l'Entreprise cible différée sera ajoutée
    assert [(j["task_name"], j["args"]) for j in connecteur.jobs.values()] == [
        ("adequation.evaluer", {"offre_id": offre})
    ]


def test_une_offre_tirage_est_dans_la_pile_des_labels_sans_score_ni_verdict_et_hors_cohérence(
    client, evaluer, a_l_aveugle
):
    offre_id = a_l_aveugle(evaluer("Pixelia", verdict="passer", score=31.0), "tirage")

    reponse = client.get("/api/labels")

    assert offre_id in [o["id"] for o in reponse.json()["pile"]]
    for interdit in ("31.0", "passer", "Un poste de data"):
        assert interdit not in reponse.text
    assert client.post(f"/api/labels/{offre_id}", json={"valeur": "no_go"}).status_code == 204
    assert offre_id not in [o["id"] for o in client.get("/api/labels").json()["pile"]]


def test_la_pile_des_labels_range_les_offres_a_l_aveugle_hors_de_l_ordre_des_identifiants(
    client, evaluer, a_l_aveugle
):
    base = [o["id"] for o in client.get("/api/labels").json()["pile"]]  # les Candidatures
    ids = [a_l_aveugle(evaluer(f"Entreprise {i}"), "tirage") for i in range(6)]

    pile = [o["id"] for o in client.get("/api/labels").json()["pile"]]

    assert pile[: len(base)] == base  # les Candidatures passées gardent leur ordre d'ajout
    aveugles = pile[len(base) :]
    assert sorted(aveugles) == ids
    assert aveugles != ids  # ni l'ordre des identifiants (collecte, par board), ni son inverse
    assert aveugles != ids[::-1]


# --- Pièges du golden set (#108) ------------------------------------------------


def _pieges_par_id(client) -> dict[str, dict]:
    return {o["id"]: o for o in client.get("/api/labels/pieges").json()["offres"]}


def test_la_vue_des_pieges_presente_les_offres_labellisees_sans_label_ni_avis(client):
    reponse = client.get("/api/labels/pieges")

    assert reponse.status_code == 200
    offres = _pieges_par_id(client)
    vectorielle = offres["03_vectorielle_ingenieur_ia_3_5_ans"]
    assert set(vectorielle) == {
        "id",
        "entreprise",
        "intitule",
        "lieu",
        "texte",
        "pieges",
        "indices",
    }
    assert vectorielle["pieges"] == ["fourchette_experience"]
    assert "3 à 5 ans" in vectorielle["texte"]
    # Seules les Offres déjà labellisées : celles de la pile n'y sont pas.
    assert "lumen_analytics_2026_10_14" not in offres
    assert "atelier_quantique_2026_11_03" not in offres
    for interdit in ("score", "verdict", "adequation", "label", "motif", "no-go"):
        assert interdit not in reponse.text.lower()


def test_la_vue_des_pieges_signale_les_candidates_avec_leur_extrait(client):
    offres = _pieges_par_id(client)

    assert offres["03_vectorielle_ingenieur_ia_3_5_ans"]["indices"] == [
        {"piege": "fourchette_experience", "extrait": "3 à 5 ans"}
    ]
    assert offres["05_orbis_conseil_client_final_nomme"]["indices"][0]["piege"] == (
        "esn_client_final"
    )
    assert offres["01_lumen_ml_engineer_junior"]["indices"] == []


def test_marquer_un_piege_ecrit_le_golden_set_et_met_a_jour_la_stratification(client, depot):
    reponse = client.put(
        "/api/labels/pieges/09_regie_data_sans_client", json={"pieges": ["esn_client_final"]}
    )

    assert reponse.status_code == 204
    [relue] = [o for o in depot.golden_set().offres if o.id == "09_regie_data_sans_client"]
    assert relue.pieges == ["esn_client_final"]
    assert relue.label.valeur == "no-go"
    assert client.get("/api/labels").json()["stratification"]["avec_pieges"] == 5
    assert _pieges_par_id(client)["09_regie_data_sans_client"]["pieges"] == ["esn_client_final"]


def test_retirer_un_piege_le_retire_du_golden_set_et_du_rapport(client, depot):
    client.put("/api/labels/pieges/08_pixelia_senior_sans_chiffre", json={"pieges": []})

    [relue] = [o for o in depot.golden_set().offres if o.id == "08_pixelia_senior_sans_chiffre"]
    assert relue.pieges == []
    stratification = client.get("/api/labels").json()["stratification"]
    assert stratification["avec_pieges"] == 3
    assert stratification["pieges_manquants"] == ["senior_sans_chiffre"]


def test_marquer_les_pieges_d_une_offre_hors_du_golden_set_repond_404(client):
    reponse = client.put("/api/labels/pieges/99_absente", json={"pieges": []})

    assert reponse.status_code == 404


def test_un_piege_inconnu_est_refuse(client, depot):
    reponse = client.put(
        "/api/labels/pieges/09_regie_data_sans_client", json={"pieges": ["inconnu"]}
    )

    assert reponse.status_code == 422


def test_marquer_les_pieges_d_un_fichier_illisible_repond_409_lisible(client, tmp_path):
    (tmp_path / "depot" / "clone" / "evaluation" / "golden_set" / "99_cassee.md").write_text(
        "cassé\n"
    )

    reponse = client.put("/api/labels/pieges/99_cassee", json={"pieges": []})

    assert reponse.status_code == 409
    assert "illisible" in reponse.json()["detail"]
