from pathlib import Path

import yaml

from assistant_emploi.config import Settings

RACINE = Path(__file__).resolve().parents[1]


def _compose() -> dict:
    return yaml.safe_load((RACINE / "compose.yml").read_text())


def test_le_service_depot_demarre_par_defaut_et_garde_son_clone_sur_un_volume():
    compose = _compose()
    depot = compose["services"]["depot"]

    assert not depot.get("profiles")
    assert depot["command"] == ["python", "-m", "assistant_emploi.depot"]
    volume, cible = depot["volumes"][0].split(":")
    assert volume in compose["volumes"]
    assert depot["environment"]["DEPOT_CLONE"] == cible
    assert "DEPOT_DEPLOY_KEY" in depot["environment"]


def test_l_api_du_depot_n_est_pas_publiee_hors_du_reseau_du_projet():
    services = _compose()["services"]
    depot = services["depot"]

    assert "ports" not in depot
    assert depot.get("network_mode") is None
    assert depot.get("networks") is None, "le réseau par défaut du Projet, et lui seul"
    assert depot["expose"] == ["8000"]
    for nom in ("web", "worker"):
        assert services[nom]["environment"]["DEPOT_API_URL"] == "http://depot:8000", nom


def test_web_et_worker_demarrent_apres_le_depot_et_postgres():
    services = _compose()["services"]

    for nom in ("web", "worker"):
        depend = services[nom]["depends_on"]
        assert depend["depot"]["condition"] == "service_healthy", nom
        assert depend["postgres"]["condition"] == "service_healthy", nom


def test_la_facade_mcp_n_est_joignable_que_par_le_port_interne_du_depot():
    """La façade MCP est servie sur `/mcp` par le service Dépôt : mêmes garanties que l'API."""
    depot = _compose()["services"]["depot"]
    url = Settings(_env_file=None).depot_api_url

    assert url == "http://depot:8000"
    assert url.rsplit(":", 1)[1] in depot["expose"]
    assert "ports" not in depot


def test_seul_le_service_depot_embarque_tex_live_pour_compiler_les_brouillons():
    services = _compose()["services"]
    dockerfile = (RACINE / "Dockerfile").read_text()

    assert services["depot"]["build"]["target"] == "depot"
    assert services["depot"]["image"] != services["web"]["image"]
    etape = dockerfile[dockerfile.index("AS depot") :]
    assert "latexmk" in etape and "texlive-latex-extra" in etape
    assert "USER assistant" in etape
    assert "latexmk" not in dockerfile[: dockerfile.index("AS depot")]
