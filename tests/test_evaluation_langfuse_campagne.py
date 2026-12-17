"""Le dataset Langfuse du golden set (#69) : l'API de Langfuse 4.91 est simulée au transport HTTP.
Les attributs d'expérience des traces sont vérifiés par `test_evaluation_campagne.py`. La
vérification dans une vraie instance est manuelle (voir la PR)."""

import json
from base64 import b64encode
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import Label, OffreLabellisee
from assistant_emploi.evaluation.langfuse_campagne import (
    DatasetCree,
    DatasetLangfuse,
    scores_langfuse,
)
from assistant_emploi.evaluation.metriques import ResultatOffre
from assistant_emploi.llm.notation_langfuse import ScoresRefuses


def offre(id: str, label: str) -> OffreLabellisee:
    return OffreLabellisee(
        id=id,
        intitule="Titre " + id,
        entreprise="Entreprise inventée",
        lieu="Paris",
        source="Test",
        label=Label(valeur=label),
        pieges=["senior_sans_chiffre"] if id == "b" else [],
        texte="Le texte complet ne part pas dans Langfuse.",
    )


def test_preparer_cree_le_dataset_par_l_api_v2_puis_une_entree_par_offre_et_rend_l_id():
    requetes: list[httpx.Request] = []

    def servir(requete: httpx.Request) -> httpx.Response:
        requetes.append(requete)
        if requete.url.path == "/api/public/v2/datasets":
            return httpx.Response(200, json={"id": "dataset-42", "name": "golden-set-test"})
        return httpx.Response(200, json={"id": "item"})

    dataset = DatasetLangfuse(
        httpx.Client(base_url="https://langfuse.test", transport=httpx.MockTransport(servir)),
        dataset="golden-set-test",
    )

    dataset_id = dataset.preparer([offre("a", "go"), offre("b", "no-go")])

    assert dataset_id == DatasetCree(nom="golden-set-test", id="dataset-42")
    assert [(r.method, r.url.path) for r in requetes] == [
        ("POST", "/api/public/v2/datasets"),
        ("POST", "/api/public/dataset-items"),
        ("POST", "/api/public/dataset-items"),
    ]
    corps = [json.loads(r.content) for r in requetes]
    assert corps[0]["name"] == "golden-set-test"
    assert corps[1] == {
        "datasetName": "golden-set-test",
        "id": "golden-set-test:a",
        "input": {"id_golden": "a", "intitule": "Titre a", "entreprise": "Entreprise inventée"},
        "expectedOutput": {"label": "go"},
        "metadata": {"pieges": []},
    }
    assert corps[2]["metadata"] == {"pieges": ["senior_sans_chiffre"]}
    assert "texte" not in json.dumps(corps)  # le texte des Offres reste dans le Dépôt
    assert not any("dataset-run-items" in r.url.path for r in requetes)


def test_le_dataset_n_existe_que_si_langfuse_est_configure_et_s_authentifie_en_basic():
    vues: list[httpx.Request] = []

    def servir(requete: httpx.Request) -> httpx.Response:
        vues.append(requete)
        return httpx.Response(200, json={"id": "d"})

    sans = Settings(_env_file=None)
    avec = Settings(
        _env_file=None,
        langfuse_host="https://langfuse.test/",
        langfuse_public_key="pk-test",
        langfuse_secret_key=SecretStr("sk-test"),
    )

    assert DatasetLangfuse.depuis_reglages(sans) is None
    dataset = DatasetLangfuse.depuis_reglages(avec, transport=httpx.MockTransport(servir))
    assert dataset is not None
    dataset.preparer([])
    jeton = b64encode(b"pk-test:sk-test").decode()
    assert vues[0].headers["authorization"] == f"Basic {jeton}"
    assert str(vues[0].url) == "https://langfuse.test/api/public/v2/datasets"


# Les scores d'une passe (Langfuse 4.91, `POST /api/public/scores`) : la comparaison des items
# d'une expérience lit les scores posés sur la trace de l'Offre et son span racine
# (`repositories/experiments.ts`, `experimentItemScoreCTE`) ; la liste des runs, ceux dont le
# `datasetRunId` est l'identifiant de l'expérience.

TRACE = "0" * 31 + "1"
RACINE = "0" * 15 + "2"


def resultat(id: str, label: str, **champs) -> ResultatOffre:
    return ResultatOffre(
        id=id,
        label=label,
        trace_id=champs.pop("trace_id", TRACE[:-1] + id[-1]),
        span_racine_id=champs.pop("span_racine_id", RACINE[:-1] + id[-1]),
        **champs,
    )


def _par_nom(scores: list[dict], trace_id: str) -> dict[str, dict]:
    return {s["name"]: s for s in scores if s.get("traceId") == trace_id}


def test_une_offre_jugee_recoit_ses_scores_sur_son_span_racine():
    go_retenue = resultat(
        "o1",
        "go",
        verdict="postuler",
        score=88.0,
        drapeau_incoherence=False,
        citations=4,
        citations_introuvables=1,
    )

    scores = scores_langfuse([go_retenue], experience_id=None)

    par_nom = _par_nom(scores, go_retenue.trace_id)
    assert set(par_nom) == {
        "juste",
        "classement",
        "score_adequation",
        "drapeau_incoherence",
        "citations_introuvables",
        "echec_sortie",
    }
    for score in par_nom.values():
        assert score["observationId"] == go_retenue.span_racine_id
        assert score["environment"] == "sdk-experiment"
        assert "datasetRunId" not in score
    assert par_nom["juste"] | {"id": None} == {
        "id": None,
        "name": "juste",
        "traceId": go_retenue.trace_id,
        "observationId": go_retenue.span_racine_id,
        "environment": "sdk-experiment",
        "dataType": "BOOLEAN",
        "value": 1,
    }
    assert (par_nom["classement"]["dataType"], par_nom["classement"]["value"]) == (
        "CATEGORICAL",
        "go_retenue",
    )
    assert (par_nom["score_adequation"]["dataType"], par_nom["score_adequation"]["value"]) == (
        "NUMERIC",
        88.0,
    )
    assert par_nom["drapeau_incoherence"]["value"] == 0
    assert par_nom["citations_introuvables"]["value"] == 1
    assert par_nom["echec_sortie"]["value"] == 0


@pytest.mark.parametrize(
    ("label", "champs", "juste", "classement"),
    [
        ("go", {"verdict": "postuler_sous_condition", "score": 60.0}, 1, "go_retenue"),
        ("go", {"verdict": "passer", "score": 30.0}, 0, "go_ratee"),
        ("go", {"elimination": "pre_tri"}, 0, "go_ratee"),
        ("no-go", {"verdict": "postuler", "score": 75.0}, 0, "no-go_retenue"),
        (
            "no-go",
            {"verdict": "postuler", "score": 75.0, "elimination": "complete"},
            1,
            "no-go_ecartee",
        ),
        ("no-go", {"verdict": "passer", "score": 20.0}, 1, "no-go_ecartee"),
    ],
)
def test_juste_compare_l_arrivee_au_digest_au_label(label, champs, juste, classement):
    offre_jugee = resultat("o1", label, **champs)

    par_nom = _par_nom(scores_langfuse([offre_jugee], experience_id=None), offre_jugee.trace_id)

    assert par_nom["juste"]["value"] == juste
    assert par_nom["classement"]["value"] == classement


def test_une_offre_eliminee_au_pre_tri_n_a_ni_score_d_adequation_ni_drapeau():
    eliminee = resultat("o1", "no-go", elimination="pre_tri")

    par_nom = _par_nom(scores_langfuse([eliminee], experience_id=None), eliminee.trace_id)

    assert set(par_nom) == {"juste", "classement", "echec_sortie"}


def test_un_echec_de_sortie_n_est_note_que_comme_tel():
    echec = resultat("o1", "go", echec_sortie=True)

    par_nom = _par_nom(scores_langfuse([echec], experience_id=None), echec.trace_id)

    assert set(par_nom) == {"echec_sortie"}
    assert par_nom["echec_sortie"]["value"] == 1


def test_une_offre_sans_texte_complet_ou_sans_trace_n_est_pas_notee():
    sans_texte = resultat("o1", "go", sans_texte_complet=True, verdict="postuler", score=90.0)
    sans_trace = resultat("o2", "go", trace_id=None, span_racine_id=None, verdict="postuler")

    assert scores_langfuse([sans_texte, sans_trace], experience_id=None) == []


def test_les_metriques_de_la_passe_sont_des_scores_du_run_de_l_experience():
    resultats = [
        resultat("o1", "go", verdict="postuler", score=95.0, alerte_immediate=True, citations=2),
        resultat("o2", "go", verdict="passer", score=40.0, citations=2),
        resultat("o3", "no-go", verdict="passer", score=20.0, citations=2),
        resultat("o4", "go", echec_sortie=True),
    ]

    scores = scores_langfuse(resultats, experience_id="exp-1")

    du_run = {s["name"]: s for s in scores if "datasetRunId" in s}
    assert {s["datasetRunId"] for s in du_run.values()} == {"exp-1"}
    assert all("traceId" not in s for s in du_run.values())
    assert all(s["dataType"] == "NUMERIC" for s in du_run.values())
    assert all(s["environment"] == "sdk-experiment" for s in du_run.values())
    assert du_run["rappel_go"]["value"] == 0.5
    assert du_run["taux_echec_sortie"]["value"] == 0.25
    assert du_run["auc"]["value"] == 1.0
    assert du_run["seuil_alerte"]["value"] == 95.0
    assert "cout_moyen" not in du_run  # aucun coût connu : pas de score plutôt qu'un zéro
    # Des identifiants stables : renvoyer les scores d'un run les remplace.
    assert du_run["rappel_go"]["id"] == "exp-1:rappel_go"
    assert scores == scores_langfuse(resultats, experience_id="exp-1")
    ids = [s["id"] for s in scores]
    assert len(ids) == len(set(ids))


def test_les_metriques_du_pre_tri_sont_des_scores_du_run():
    resultats = [
        resultat(
            "o1",
            "no-go",
            motif_eliminatoire=True,
            elimination="pre_tri",
            cout_pre_tri=Decimal("0.002"),
        ),
        resultat("o2", "no-go", verdict="passer", score=20.0, cout_pre_tri=Decimal("0.004")),
    ]

    du_run = {
        s["name"]: s
        for s in scores_langfuse(resultats, experience_id="exp-1")
        if "datasetRunId" in s
    }

    assert du_run["taux_no_go_elimines_pre_tri"]["value"] == 0.5
    assert du_run["taux_no_go_eliminatoires_elimines_pre_tri"]["value"] == 1.0
    assert du_run["cout_pre_tri_moyen"]["value"] == 0.003


def test_noter_envoie_les_scores_en_un_lot_et_refuse_un_rejet_partiel():
    requetes: list[httpx.Request] = []
    statut = 202

    def servir(requete: httpx.Request) -> httpx.Response:
        requetes.append(requete)
        if statut == 207:
            return httpx.Response(
                207, json={"accepted": 1, "rejected": 1, "errors": [{"message": "valeur"}]}
            )
        return httpx.Response(202, json={"message": "Accepted"})

    dataset = DatasetLangfuse(
        httpx.Client(base_url="https://langfuse.test", transport=httpx.MockTransport(servir))
    )
    scores = scores_langfuse([resultat("o1", "go", verdict="postuler", score=90.0)], "exp-1")

    dataset.noter(scores)
    assert [(r.method, r.url.path) for r in requetes] == [("POST", "/api/public/scores")]
    assert json.loads(requetes[0].content) == scores

    statut = 207
    with pytest.raises(ScoresRefuses, match="1 scores refusés.*valeur"):
        dataset.noter(scores)
    dataset.noter([])  # rien à envoyer : aucune requête
    assert len(requetes) == 2
