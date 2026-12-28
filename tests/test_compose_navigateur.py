"""Le navigateur supervisé du compose (#64) : `neko` (Chromium persistant, WebRTC) et `pilote`
(même image que web et worker, sur le réseau de neko). Le compose est lu en YAML, puis rendu par
`docker compose config` avec et sans la surcharge d'aspire."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from assistant_emploi.config import Settings
from assistant_emploi.navigateur.chemins import CANDIDATURES_DANS_LE_NAVIGATEUR

RACINE = Path(__file__).resolve().parents[1]
CDP = 9222
IP_TAILSCALE = "100.64.0.7"
MOT_DE_PASSE = "mdp-utilisateur-fictif"
MOT_DE_PASSE_ADMIN = "mdp-admin-fictif"
FICHIERS = {"local": ["compose.yml"], "aspire": ["compose.yml", "compose.aspire.yml"]}


def _compose(fichier: str = "compose.yml") -> dict:
    return yaml.safe_load((RACINE / fichier).read_text())


def _rendu(fichiers: list[str]) -> dict:
    """Le compose tel que Docker le résout (variables, ancres, surcharges fusionnées)."""
    if shutil.which("docker") is None:
        pytest.skip("docker absent")
    commande = ["docker", "compose"]
    for fichier in fichiers:
        commande += ["-f", fichier]
    commande += ["config", "--format", "json"]
    environnement = {
        "PATH": os.environ["PATH"],
        "TAILSCALE_IP": IP_TAILSCALE,
        # Exigés par compose.aspire.yml, sans repli.
        "NEKO_PASSWORD": MOT_DE_PASSE,
        "NEKO_PASSWORD_ADMIN": MOT_DE_PASSE_ADMIN,
    }
    resultat = subprocess.run(
        commande, cwd=RACINE, env=environnement, capture_output=True, text=True, check=False
    )
    assert resultat.returncode == 0, resultat.stderr
    return json.loads(resultat.stdout)


@pytest.fixture(params=FICHIERS, ids=FICHIERS)
def rendu(request) -> dict:
    return _rendu(FICHIERS[request.param])


def _publies(service: dict) -> set[int]:
    ports = {int(p["target"]) for p in service.get("ports", [])}
    ports |= {int(p["published"]) for p in service.get("ports", []) if p.get("published")}
    return ports | {int(p) for p in service.get("expose", [])}


def test_le_port_du_cdp_n_est_publie_par_aucun_service(rendu):
    for nom, service in rendu["services"].items():
        assert CDP not in _publies(service), nom
    # Ni dans le YAML brut, où une variable pourrait le masquer.
    for fichier in ("compose.yml", "compose.aspire.yml"):
        for nom, service in _compose(fichier)["services"].items():
            for port in [*service.get("ports", []), *service.get("expose", [])]:
                assert str(CDP) not in str(port), (fichier, nom)


def test_pilote_partage_le_reseau_de_neko_et_n_en_a_pas_d_autre(rendu):
    pilote = rendu["services"]["pilote"]

    assert pilote["network_mode"] == "service:neko"
    assert "networks" not in pilote
    assert "ports" not in pilote
    assert pilote["command"] == ["python", "-m", "assistant_emploi.navigateur"]
    assert pilote["image"] == rendu["services"]["worker"]["image"]


def test_pilote_attend_postgres_et_neko_et_suit_ses_redemarrages(rendu):
    """`up` qui recrée neko, ou `restart neko`, laisse sinon pilote sur l'ancien réseau."""
    pilote = rendu["services"]["pilote"]
    attentes = pilote["depends_on"]

    assert attentes["postgres"]["condition"] == "service_healthy"
    assert attentes["neko"]["condition"] == "service_healthy"
    assert attentes["neko"]["restart"] is True
    assert pilote["restart"] == "unless-stopped"  # il sort si le CDP disparaît, Docker le relance
    assert pilote["healthcheck"]["test"][0] == "CMD"
    assert "DATABASE_URL" in pilote["environment"]


def _montage(service: dict, cible: str) -> dict:
    [montage] = [v for v in service["volumes"] if v["target"] == cible]
    return montage


def test_seuls_les_pdf_des_candidatures_sont_montes_en_lecture_seule_au_meme_chemin(rendu):
    """Exception à l'ADR 0001 : ni le Profil, ni les Fiches projet, ni `.git` ne sont montés
    dans le navigateur, que l'utilisateur pilote depuis un sélecteur de fichiers."""
    services = rendu["services"]
    cible = CANDIDATURES_DANS_LE_NAVIGATEUR  # dans le home de neko, où s'ouvre le sélecteur

    for nom in ("neko", "pilote"):
        montage = _montage(services[nom], cible)
        assert montage["source"] == "depot-clone", nom
        assert montage["read_only"] is True, nom
        assert montage["volume"]["subpath"] == "Candidatures", nom
        assert not [v for v in services[nom]["volumes"] if v["target"].startswith("/depot")], nom
    # Même chemin que le clone du service Dépôt (`/depot`) : celui que le Dossier écrit.
    assert _montage(services["depot"], "/depot")["source"] == "depot-clone"


def test_neko_attend_le_clone_dont_il_monte_un_sous_dossier(rendu):
    """`subpath` échoue si le dossier n'existe pas encore dans le volume."""
    assert rendu["services"]["neko"]["depends_on"]["depot"]["condition"] == "service_healthy"


def test_le_profil_de_chromium_est_dans_un_volume_persistant(rendu):
    profil = _montage(rendu["services"]["neko"], "/home/neko/.config/chromium")

    assert profil["type"] == "volume"
    assert profil["source"] == "neko-profil"
    assert not profil.get("read_only")
    assert "neko-profil" in _compose()["volumes"]


def _fichier_monte(rendu: dict, cible: str) -> str:
    source = Path(_montage(rendu["services"]["neko"], cible)["source"])
    assert source.is_relative_to(RACINE / "docker" / "neko")
    return source.read_text()


def test_la_policy_de_neko_remplace_celle_de_l_image(rendu):
    policy = json.loads(_fichier_monte(rendu, "/etc/chromium/policies/managed/policies.json"))

    assert policy["DeveloperToolsAvailability"] == 1  # l'image impose 2, qui bloque le CDP
    assert policy["AllowFileSelectionDialogs"] is True
    assert policy["DefaultPopupsSetting"] == 1


def test_chromium_garde_son_profil_ouvre_le_cdp_et_parle_francais(rendu):
    conf = _fichier_monte(rendu, "/etc/neko/supervisord/chromium.conf")
    drapeaux = conf.split("[program:chromium]")[1].split("[program:")[0].split()

    assert "--bwsi" not in drapeaux
    assert f"--remote-debugging-port={CDP}" in drapeaux
    assert "--lang=fr-FR" in drapeaux
    assert "--user-data-dir=/home/neko/.config/chromium" in drapeaux


def test_webrtc_passe_par_un_seul_port_udp_publie_sur_l_ip_tailscale(rendu):
    neko = rendu["services"]["neko"]
    env = neko["environment"]
    port = int(env["NEKO_WEBRTC_UDPMUX"])
    udp = [p for p in neko["ports"] if p["protocol"] == "udp"]

    assert env["NEKO_WEBRTC_NAT1TO1"] == IP_TAILSCALE
    assert "NEKO_WEBRTC_EPR" not in env
    assert [(p["host_ip"], int(p["target"]), int(p["published"])) for p in udp] == [
        (IP_TAILSCALE, port, port)
    ]


def test_l_interface_de_neko_n_est_publiee_que_sur_127_0_0_1(rendu):
    tcp = [p for p in rendu["services"]["neko"]["ports"] if p["protocol"] == "tcp"]

    assert [(p["host_ip"], int(p["target"])) for p in tcp] == [("127.0.0.1", 8080)]
    assert [int(p["published"]) for p in tcp] == [8445]  # celui que `tailscale serve` sert


def test_neko_a_besoin_de_memoire_partagee(rendu):
    assert int(rendu["services"]["neko"]["shm_size"]) == 2 * 1024**3


def test_le_env_exemple_documente_l_ip_tailscale_et_les_mots_de_passe_de_neko():
    variables = {
        ligne.split("=", 1)[0].lstrip("# ")
        for ligne in (RACINE / ".env.example").read_text().splitlines()
        if "=" in ligne
    }

    assert {"TAILSCALE_IP", "NEKO_PASSWORD", "NEKO_PASSWORD_ADMIN"} <= variables


@pytest.mark.parametrize("service", ["pilote", "web"])
def test_les_instantanes_sont_dans_un_volume_prive(rendu, service):
    """« Enregistrer cette page » écrit dans `instantanes_dir`, hors du dépôt public : `pilote`
    pour neko (#95), `web` pour l'extension (#126)."""
    montage = _montage(rendu["services"][service], str(Settings().instantanes_dir))

    assert montage["type"] == "volume"
    assert montage["source"] == "instantanes"
    assert not montage.get("read_only")
    assert "instantanes" in rendu["volumes"]
    assert not [v for v in rendu["services"]["neko"]["volumes"] if v["target"] == montage["target"]]


def test_sur_aspire_neko_et_pilote_sont_durcis_et_redemarrent():
    aspire = _compose("compose.aspire.yml")["services"]

    for nom in ("neko", "pilote"):
        assert "NET_RAW" in aspire[nom]["cap_drop"], nom
        assert "no-new-privileges:true" in aspire[nom]["security_opt"], nom
        assert aspire[nom]["restart"] == "unless-stopped", nom
        # Le réseau de pilote est celui de neko : `network_mode` exclut toute clé `networks`.
        assert "networks" not in aspire[nom], nom


def test_neko_garde_la_policy_minimale_de_la_spec():
    """Ni extensions forcées, ni caméra, ni autoplay : rien qui élargisse l'empreinte."""
    policy = json.loads((RACINE / "docker/neko/policies.json").read_text())

    assert not {k for k in policy if k.startswith("ExtensionInstall")}
    assert not {"VideoCaptureAllowed", "AutoplayAllowed", "URLAllowlist"} & set(policy)
    assert "file://*" in policy["URLBlocklist"]
    assert policy["DownloadRestrictions"] == 3


def test_en_local_neko_a_deux_mots_de_passe_de_developpement_distincts():
    env = _compose()["services"]["neko"]["environment"]
    utilisateur = env["NEKO_MEMBER_MULTIUSER_USER_PASSWORD"]
    admin = env["NEKO_MEMBER_MULTIUSER_ADMIN_PASSWORD"]

    assert utilisateur == "${NEKO_PASSWORD:-neko-dev}"
    assert admin == "${NEKO_PASSWORD_ADMIN:-neko-dev-admin}"


def test_sur_aspire_neko_exige_deux_mots_de_passe_et_sert_le_port_8445():
    rendu = _rendu(FICHIERS["aspire"])
    neko = rendu["services"]["neko"]
    env = neko["environment"]

    assert env["NEKO_MEMBER_MULTIUSER_USER_PASSWORD"] == MOT_DE_PASSE
    assert env["NEKO_MEMBER_MULTIUSER_ADMIN_PASSWORD"] == MOT_DE_PASSE_ADMIN
    assert MOT_DE_PASSE != MOT_DE_PASSE_ADMIN
    web = [p for p in neko["ports"] if p["protocol"] == "tcp"]
    assert [(p["host_ip"], int(p["published"])) for p in web] == [("127.0.0.1", 8445)]


@pytest.mark.parametrize("manquante", ["NEKO_PASSWORD", "NEKO_PASSWORD_ADMIN"])
def test_sur_aspire_sans_mot_de_passe_le_compose_refuse_de_se_lire(manquante):
    if shutil.which("docker") is None:
        pytest.skip("docker absent")
    environnement = {"PATH": os.environ["PATH"], "NEKO_PASSWORD": "a", "NEKO_PASSWORD_ADMIN": "b"}
    del environnement[manquante]
    commande = ["docker", "compose", "-f", "compose.yml", "-f", "compose.aspire.yml", "config"]

    resultat = subprocess.run(
        commande, cwd=RACINE, env=environnement, capture_output=True, text=True, check=False
    )

    assert resultat.returncode != 0
    assert manquante in resultat.stderr
