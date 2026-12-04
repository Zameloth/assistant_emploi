import re
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]


def _services() -> dict:
    return yaml.safe_load((RACINE / "compose.yml").read_text())["services"]


def test_bridge_est_un_service_par_defaut_dont_rien_ne_depend():
    services = _services()

    assert not services["bridge"].get("profiles")
    for nom, service in services.items():
        assert "bridge" not in service.get("depends_on", {}), nom


def test_bridge_garde_son_compte_sur_un_volume_et_n_est_pas_publie_sur_l_hote():
    bridge = _services()["bridge"]

    assert any(v.endswith(":/root") for v in bridge["volumes"])
    assert "ports" not in bridge
    assert {"143", "25"} <= {str(p) for p in bridge["expose"]}


def test_bridge_est_construit_depuis_les_sources_a_une_version_epinglee():
    build = _services()["bridge"]["build"]

    assert (RACINE / build["context"] / "Dockerfile").is_file()
    assert re.search(r"v\d+\.\d+\.\d+", build["args"]["version"])


def test_le_worker_recoit_les_identifiants_de_bridge_sans_valeur_par_defaut():
    env = _services()["worker"]["environment"]

    assert env["BRIDGE_UTILISATEUR"] == "${BRIDGE_UTILISATEUR:-}"
    assert env["BRIDGE_MOT_DE_PASSE"] == "${BRIDGE_MOT_DE_PASSE:-}"
    assert env["BRIDGE_HOTE"] == "bridge"
