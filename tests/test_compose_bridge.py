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

    assert any(v.startswith("bridge-data:") for v in bridge["volumes"])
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


def test_bridge_epingle_le_commit_du_tag_et_les_images_de_base_par_condensat():
    racine = RACINE / _services()["bridge"]["build"]["context"]
    args = _services()["bridge"]["build"]["args"]
    dockerfile = (racine / "Dockerfile").read_text()

    assert re.search(r"[0-9a-f]{40}", args["commit"])
    assert "rev-parse HEAD" in dockerfile and '= "${commit}"' in dockerfile
    bases = re.findall(r"^FROM (\S+)", dockerfile, re.MULTILINE)
    assert bases and all(re.search(r"@sha256:[0-9a-f]{64}$", base) for base in bases)
    assert not any("sid" in base for base in bases)


def test_bridge_ne_tourne_pas_en_root_et_son_volume_est_celui_de_son_home():
    racine = RACINE / _services()["bridge"]["build"]["context"]
    dockerfile = (racine / "Dockerfile").read_text()

    assert "useradd --system --uid 10001" in dockerfile
    assert re.search(r"^USER bridge$", dockerfile, re.MULTILINE)
    assert any(v.endswith(":/home/bridge") for v in _services()["bridge"]["volumes"])


def test_bridge_a_un_healthcheck_qui_ne_demande_pas_de_compte_connecte():
    healthcheck = _services()["bridge"]["healthcheck"]

    assert "1143" in " ".join(healthcheck["test"])
    assert "LOGIN" not in " ".join(healthcheck["test"]).upper()


def test_le_service_bridge_demarre_en_noninteractive_et_l_init_garde_la_cli():
    entrypoint = (RACINE / "docker" / "bridge" / "entrypoint.sh").read_text()

    assert "--noninteractive" in entrypoint
    assert "mkfifo" not in entrypoint
    assert "--cli" in entrypoint
