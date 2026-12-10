"""L'expérience Langfuse d'une passe (#69) : un dataset du golden set, un run par passe, et un
lien run → trace pour chaque Offre. L'API Langfuse est simulée au transport HTTP : la vérification
dans une vraie instance est manuelle (voir la PR)."""

import json
from base64 import b64encode

import httpx
from pydantic import SecretStr

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import Label, OffreLabellisee
from assistant_emploi.evaluation.campagne import Marqueurs, Passe
from assistant_emploi.evaluation.experience_langfuse import ExperienceLangfuse
from assistant_emploi.evaluation.metriques import ResultatOffre

MARQUEURS = Marqueurs("v1", "v2", "modele/triage", "modele/complet", "high", "high")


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


def test_une_passe_cree_le_dataset_ses_items_et_un_lien_run_trace_par_offre():
    requetes: list[httpx.Request] = []

    def servir(requete: httpx.Request) -> httpx.Response:
        requetes.append(requete)
        return httpx.Response(200, json={"id": "ok"})

    experience = ExperienceLangfuse(
        httpx.Client(
            base_url="https://langfuse.test",
            auth=("pk-test", "sk-test"),
            transport=httpx.MockTransport(servir),
        ),
        dataset="golden-set-test",
    )
    passe = Passe(
        resultats=[
            ResultatOffre("a", "go", verdict="postuler", score=91.0),
            ResultatOffre("b", "no-go", elimination="pre_tri"),
            ResultatOffre("c", "go", verdict="passer", score=40.0),
        ],
        marqueurs=MARQUEURS,
        nom_du_run="v1-modele-triage-high-r1",
        traces={"a": "t" * 32, "b": "u" * 32, "c": None},
    )

    experience.enregistrer(passe, [offre("a", "go"), offre("b", "no-go"), offre("c", "go")])

    chemins = [(r.method, r.url.path) for r in requetes]
    assert chemins == [
        ("POST", "/api/public/datasets"),
        ("POST", "/api/public/dataset-items"),
        ("POST", "/api/public/dataset-items"),
        ("POST", "/api/public/dataset-items"),
        ("POST", "/api/public/dataset-run-items"),
        ("POST", "/api/public/dataset-run-items"),  # « c » n'a pas de trace : pas de lien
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
    lien = corps[4]
    assert lien["runName"] == "v1-modele-triage-high-r1"
    assert (lien["datasetItemId"], lien["traceId"]) == ("golden-set-test:a", "t" * 32)
    assert lien["metadata"] == {
        "version_prompt_pre_tri": "v1",
        "version_prompt_adequation_complete": "v2",
        "modele_triage": "modele/triage",
        "modele_adequation": "modele/complet",
        "effort": "high",
        "verdict": "postuler",
        "score": 91.0,
        "elimination": None,
    }
    assert corps[5]["metadata"]["elimination"] == "pre_tri"


def test_l_experience_n_existe_que_si_langfuse_est_configure():
    sans = Settings(_env_file=None)
    avec = Settings(
        _env_file=None,
        langfuse_host="https://langfuse.test/",
        langfuse_public_key="pk-test",
        langfuse_secret_key=SecretStr("sk-test"),
    )

    assert ExperienceLangfuse.depuis_reglages(sans) is None
    experience = ExperienceLangfuse.depuis_reglages(avec)
    assert experience is not None
    jeton = b64encode(b"pk-test:sk-test").decode()
    assert experience.client.headers["authorization"] == f"Basic {jeton}"
    assert str(experience.client.base_url).rstrip("/") == "https://langfuse.test"
