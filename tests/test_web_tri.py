"""API de l'onglet Tri et de la fiche de l'Offre : la pile, les trois gestes, les Labels du
live set."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.golden_set import devoiler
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
    evaluer("Brumeval", elimination="pre_tri")
    evaluer("Ondalis", elimination="pre_tri")

    tri = client.get("/api/tri").json()

    assert [o["id"] for o in tri["pile"]] == [a_trier]
    assert (tri["nb_passer"], tri["nb_eliminees"]) == (1, 2)


def _apparition_sur(engine, entreprise: str, source: str, publiee_le: date | None) -> None:
    """Une autre Apparition de l'Offre fictive (même URL), qui annonce `publiee_le`."""
    with Session(engine) as session, session.begin():
        enregistrer_offre(
            session,
            source=source,
            entreprise=entreprise,
            titre="Ingénieur data",
            ville="Paris",
            url=f"https://example.com/{entreprise.lower()}/1",
            vue_le=datetime(2026, 12, 2, tzinfo=UTC),
            publiee_le=publiee_le,
        )


@pytest.mark.parametrize(
    ("apparitions", "publiee_le", "approximative"),
    [
        pytest.param([], None, False, id="aucune Source ne la date"),
        pytest.param(
            [("greenhouse", date(2026, 11, 21)), ("indeed", date(2026, 11, 25))],
            "2026-11-21",
            False,
            id="la plus ancienne, exacte",
        ),
        pytest.param(
            [("greenhouse", date(2026, 11, 25)), ("indeed", date(2026, 11, 21))],
            "2026-11-21",
            True,
            id="la plus ancienne vient d'Indeed",
        ),
        pytest.param(
            [("indeed", date(2026, 11, 21)), ("greenhouse", date(2026, 11, 21))],
            "2026-11-21",
            False,
            id="une Source exacte confirme le jour d'Indeed",
        ),
    ],
)
def test_la_pile_donne_la_date_de_publication_de_l_offre_approximative_si_indeed_seul_la_donne(
    client, engine, evaluer, apparitions, publiee_le, approximative
):
    evaluer("Pixelia")
    for source, jour in apparitions:
        _apparition_sur(engine, "Pixelia", source, jour)

    [offre] = client.get("/api/tri").json()["pile"]

    assert (offre["publiee_le"], offre["publiee_le_approximative"]) == (publiee_le, approximative)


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


# Offres d'alerte labellisées à l'aveugle (#87)


def test_une_offre_d_alerte_tiree_n_expose_ni_score_ni_verdict_ni_rien_qui_les_trahit(
    client, evaluer, a_l_aveugle
):
    offre_id = a_l_aveugle(evaluer("Pixelia", score=87.5, alerte=True, condition="Remote."))

    reponse = client.get("/api/tri")

    [offre] = reponse.json()["pile"]
    assert offre["id"] == offre_id
    assert offre["a_l_aveugle"] is True
    assert offre["adequation"] is None
    for trahison in (
        "87.5",
        "postuler",
        "Un poste de data chez Pixelia",
        "Python et SQL",
        "Remote",
    ):
        assert trahison not in reponse.text
    assert offre["texte"] == "Nous cherchons un ingénieur data. Python, SQL."


def test_une_offre_a_l_aveugle_est_dans_la_pile_quel_que_soit_son_verdict_sans_etre_comptee(
    client, evaluer, a_l_aveugle
):
    a_passer = a_l_aveugle(evaluer("Cobaltix", verdict="passer", score=20.0))
    eliminee = a_l_aveugle(evaluer("Brumeval", elimination="pre_tri"))
    evaluer("Ondalis", verdict="passer", score=30.0)

    tri = client.get("/api/tri").json()

    assert sorted(o["id"] for o in tri["pile"]) == sorted([a_passer, eliminee])
    assert (tri["nb_passer"], tri["nb_eliminees"]) == (1, 0)


def test_les_offres_a_l_aveugle_sont_en_tete_quel_que_soit_leur_score(client, evaluer, a_l_aveugle):
    ordinaire = evaluer("Pixelia", score=99.0, alerte=True)
    faible = a_l_aveugle(evaluer("Cobaltix", score=41.0))
    forte = a_l_aveugle(evaluer("Brumeval", score=95.0, alerte=True))

    pile = client.get("/api/tri").json()["pile"]

    assert [o["id"] for o in pile] == [faible, forte, ordinaire]


def test_la_fiche_d_une_offre_a_l_aveugle_cache_son_adequation(client, evaluer, a_l_aveugle):
    offre_id = a_l_aveugle(evaluer("Pixelia", score=87.5, alerte=True))

    reponse = client.get(f"/api/offres/{offre_id}")

    fiche = reponse.json()
    assert (fiche["a_l_aveugle"], fiche["adequation"]) == (True, None)
    assert fiche["etat_adequation"] == "absente"  # ni l'état ni le délai ne trahissent le Pré-tri
    assert "87.5" not in reponse.text
    assert "postuler" not in reponse.text


def test_le_label_donne_depuis_le_tri_devoile_l_adequation_et_le_tri_continue(
    client, depot, evaluer, a_l_aveugle
):
    offre_id = a_l_aveugle(evaluer("Pixelia", score=87.5))

    geste = client.post(f"/api/labels/{offre_id}", json={"valeur": "go"})

    assert geste.status_code == 204
    [offre] = client.get("/api/tri").json()["pile"]
    assert offre["a_l_aveugle"] is False
    assert (offre["adequation"]["score"], offre["adequation"]["verdict"]) == (87.5, "postuler")
    assert [o.id for o in depot.golden_set().offres if o.id == f"alerte_{offre_id}"] == [
        f"alerte_{offre_id}"
    ]
    assert client.post(f"/api/offres/{offre_id}/plus-tard").status_code == 204


def test_ni_ecarter_ni_plus_tard_ni_postuler_avant_le_label_d_une_offre_a_l_aveugle(
    client, evaluer, a_l_aveugle
):
    offre_id = a_l_aveugle(evaluer("Pixelia"))

    assert client.post(f"/api/offres/{offre_id}/ecarter", json={}).status_code == 409
    assert client.post(f"/api/offres/{offre_id}/plus-tard").status_code == 409
    assert client.post("/api/candidatures", json={"offre_id": offre_id}).status_code == 409
    [offre] = client.get("/api/tri").json()["pile"]
    assert offre["a_l_aveugle"] is True


def test_le_tri_et_la_fiche_ne_dependent_pas_du_service_depot(
    client, depot, evaluer, a_l_aveugle, monkeypatch
):
    """Une panne ou une lenteur du Dépôt ne doit pas faire tomber le Tri (rattrapage planifié)."""

    def en_panne():
        raise RuntimeError("service Dépôt injoignable")

    monkeypatch.setattr(depot, "golden_set", en_panne)
    offre_id = a_l_aveugle(evaluer("Pixelia", score=87.5))

    [offre] = client.get("/api/tri").json()["pile"]
    fiche = client.get(f"/api/offres/{offre_id}")

    assert (offre["a_l_aveugle"], fiche.status_code) == (True, 200)


# Offres `tirage` : déjà évaluées, tirées au sort pour le golden set (#103)


def test_une_offre_tirage_n_expose_ni_score_ni_verdict_ni_motifs_du_pre_tri_ni_rang(
    client, evaluer, a_l_aveugle
):
    ordinaire = evaluer("Pixelia", score=99.0, alerte=True)
    eliminee = a_l_aveugle(evaluer("Brumeval", elimination="pre_tri"), "tirage")
    forte = a_l_aveugle(evaluer("Cobaltix", score=95.5, alerte=True, condition="Remote."), "tirage")

    reponse = client.get("/api/tri")

    pile = reponse.json()["pile"]
    assert [o["id"] for o in pile] == [forte, eliminee, ordinaire]  # hachage de leur id golden
    for offre in pile[:2]:
        assert (offre["a_l_aveugle"], offre["adequation"]) == (True, None)
    for trahison in ("95.5", "postuler", "contrat", "stage", "Un poste de data chez Cobaltix"):
        assert trahison not in json.dumps(pile[:2])
    fiche = client.get(f"/api/offres/{eliminee}")
    assert (fiche.json()["a_l_aveugle"], fiche.json()["adequation"]) == (True, None)
    assert fiche.json()["etat_adequation"] == "absente"
    assert "stage" not in fiche.text


def test_le_label_d_une_offre_tirage_s_ecrit_au_golden_set_la_devoile_et_ne_remet_rien_en_file(
    client, depot, evaluer, a_l_aveugle
):
    from assistant_emploi.evaluation.golden_set import stratification

    offre_id = a_l_aveugle(evaluer("Pixelia", verdict="passer", score=31.0), "tirage")
    avant = stratification(depot.golden_set().offres)

    geste = client.post(f"/api/labels/{offre_id}", json={"valeur": "go"})

    assert geste.status_code == 204
    tri = client.get("/api/tri").json()
    assert (tri["pile"], tri["nb_passer"]) == ([], 1)
    fiche = client.get(f"/api/offres/{offre_id}").json()
    assert (fiche["a_l_aveugle"], fiche["adequation"]["score"]) == (False, 31.0)
    assert f"tirage_{offre_id}" in [o.id for o in depot.golden_set().offres]
    assert stratification(depot.golden_set().offres).go == avant.go + 1
    assert client.app.state.job_queue.connector.jobs == {}


def test_les_offres_a_l_aveugle_ne_sont_pas_rangees_par_identifiant_mais_en_tete(
    client, evaluer, a_l_aveugle
):
    # Les identifiants suivent l'ordre de collecte (contigus par board) : les ranger par
    # identifiant laisserait deviner d'où vient une série d'Offres. Ordre attendu : celui du
    # hachage de « ordre:<id golden> », calculé à part (tirage_1..6).
    ids = [a_l_aveugle(evaluer(f"Entreprise {i}", score=50.0 + i), "tirage") for i in range(6)]
    ordinaire = evaluer("Ordinaire", score=99.0, alerte=True)

    pile = [o["id"] for o in client.get("/api/tri").json()["pile"]]

    assert pile == [ids[2], ids[1], ids[4], ids[3], ids[0], ids[5], ordinaire]


# La file « À lire » : les Offres jugées « postuler sous condition » sans aucun texte (#149)


@pytest.fixture
def sans_texte(evaluer):
    """Une Offre jugée « postuler sous condition » sur son seul résumé : à lire."""

    def _evaluer(entreprise: str, **options) -> int:
        defauts = {"verdict": "postuler_sous_condition", "texte": None, "texte_complet": False}
        return evaluer(entreprise, **(defauts | options))

    return _evaluer


def _a_lire(client) -> list[int]:
    return client.get("/api/tri").json()["a_lire"]


def test_la_file_a_lire_range_par_score_les_offres_sans_texte_sous_condition(client, sans_texte):
    moyenne = sans_texte("Cobaltix", score=55.0)
    forte = sans_texte("Pixelia", score=68.0)
    # Une Alerte immédiate passe en tête de la pile, pas de la file.
    faible = sans_texte("Brumeval", score=50.0, alerte=True)

    assert _a_lire(client) == [forte, moyenne, faible]


@pytest.mark.parametrize(
    "options",
    [
        pytest.param({"texte": "Le texte complet."}, id="texte complet"),
        pytest.param({"texte": "Un extrait…", "texte_partiel": True}, id="texte partiel"),
        pytest.param({"verdict": "postuler"}, id="Verdict « postuler »"),
        pytest.param({"verdict": "passer"}, id="Verdict « passer »"),
        pytest.param({"elimination": "pre_tri"}, id="éliminée"),
        pytest.param({"etape": "pre_tri_fait"}, id="Adéquation pas terminée"),
    ],
)
def test_une_offre_avec_du_texte_ou_un_autre_verdict_n_est_pas_a_lire(client, sans_texte, options):
    sans_texte("Pixelia", **options)

    assert _a_lire(client) == []


def test_la_derniere_adequation_terminee_decide_de_la_file_a_lire(client, sans_texte):
    reclassee = sans_texte("Pixelia")
    sans_texte("Pixelia", verdict="postuler", evaluee_le=datetime(2026, 12, 3, 7, tzinfo=UTC))
    en_cours = sans_texte("Cobaltix")
    sans_texte("Cobaltix", etape="pre_tri_fait", evaluee_le=datetime(2026, 12, 3, 7, tzinfo=UTC))

    assert _a_lire(client) == [en_cours]
    assert reclassee in [o["id"] for o in client.get("/api/tri").json()["pile"]]


@pytest.mark.parametrize("geste", ["ecarter", "plus-tard"])
def test_une_offre_decidee_n_est_plus_a_lire_plus_tard_compris(client, sans_texte, geste):
    offre_id = sans_texte("Pixelia")

    client.post(f"/api/offres/{offre_id}/{geste}", json={})

    assert _a_lire(client) == []


def test_une_offre_qui_a_sa_candidature_n_est_pas_a_lire(client, sans_texte):
    sans_texte("Pixelia")

    client.post(
        "/api/candidatures",
        json={"url": "https://example.com/pixelia/1", "entreprise": "Pixelia", "titre": "x"},
    )

    assert _a_lire(client) == []


def test_une_offre_sans_url_ou_disparue_n_est_pas_a_lire(client, session, sans_texte):
    sans_url = session.get_one(OffreCanonique, sans_texte("Pixelia"))
    sans_url.apparitions[0].url = None
    disparue = session.get_one(OffreCanonique, sans_texte("Cobaltix"))
    disparue.disparue_le = datetime(2026, 12, 2, tzinfo=UTC)
    session.commit()

    assert _a_lire(client) == []


@pytest.mark.parametrize("origine", ["alerte", "tirage"])
def test_une_offre_a_l_aveugle_n_est_jamais_a_lire_et_rien_ne_la_trahit(
    client, sans_texte, a_l_aveugle, origine
):
    offre_id = a_l_aveugle(sans_texte("Pixelia", score=61.5), origine)

    reponse = client.get("/api/tri")

    tri = reponse.json()
    assert (tri["a_lire"], tri["nb_passer"], tri["nb_eliminees"]) == ([], 0, 0)
    assert [o["id"] for o in tri["pile"]] == [offre_id]
    for trahison in ("61.5", "postuler", "sous_condition"):
        assert trahison not in reponse.text


@pytest.mark.parametrize("origine", ["alerte", "tirage"])
def test_une_offre_du_golden_set_labellisee_n_est_pas_a_lire(
    client, session, sans_texte, a_l_aveugle, origine
):
    # Dévoilée, elle garde l'Adéquation que l'utilisateur a labellisée : la lire ne la reclasse pas.
    # Labellisée avant #150, qui refuse désormais un Label sans texte.
    offre_id = a_l_aveugle(sans_texte("Pixelia"), origine)
    devoiler(session, offre_id, HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)))
    session.commit()

    tri = client.get("/api/tri").json()
    assert [(o["id"], o["a_l_aveugle"]) for o in tri["pile"]] == [(offre_id, False)]
    assert tri["a_lire"] == []


def test_les_offres_a_lire_restent_dans_la_pile_a_leur_rang(client, evaluer, sans_texte):
    moyenne = sans_texte("Cobaltix", score=65.0)
    bonne = evaluer("Pixelia", score=85.0)
    faible = evaluer("Brumeval", score=60.0)

    tri = client.get("/api/tri").json()

    assert [o["id"] for o in tri["pile"]] == [bonne, moyenne, faible]
    assert tri["a_lire"] == [moyenne]


def _poser_le_texte(client, description: str):
    return client.post(
        "/api/navigateur/offre/texte",
        json={"url": "https://example.com/pixelia/1", "json_ld": [], "description": description},
    )


def test_une_offre_quitte_la_file_des_que_son_texte_est_pose(client, sans_texte):
    offre_id = sans_texte("Pixelia")

    assert _poser_le_texte(client, "<p>Le poste.</p>").status_code == 200

    tri = client.get("/api/tri").json()  # la nouvelle Adéquation n'est pas encore faite
    assert tri["a_lire"] == []
    assert [o["id"] for o in tri["pile"]] == [offre_id]


def test_une_offre_reste_a_lire_apres_une_lecture_en_echec(client, sans_texte):
    offre_id = sans_texte("Pixelia")

    assert _poser_le_texte(client, "<div> </div>").status_code == 422

    assert _a_lire(client) == [offre_id]
