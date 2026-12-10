"""Le dataset Langfuse du golden set (#69) : l'API de Langfuse 4.91 est simulée au transport HTTP.
Les attributs d'expérience des traces sont vérifiés par `test_evaluation_campagne.py`. La
vérification dans une vraie instance est manuelle (voir la PR)."""

import json
from base64 import b64encode

import httpx
from pydantic import SecretStr

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import Label, OffreLabellisee
from assistant_emploi.evaluation.langfuse_campagne import DatasetCree, DatasetLangfuse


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
