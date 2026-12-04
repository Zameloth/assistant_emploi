"""Démarrage du service Dépôt : l'environnement git (deploy key, known_hosts) tiré des réglages."""

import base64
import shlex
from pathlib import Path

import pytest

from assistant_emploi.config import Settings
from assistant_emploi.depot.compilation import ConfigCompilation
from assistant_emploi.depot.demarrage import (
    ConfigurationSshIncomplete,
    config_compilation,
    environnement_git,
)

CLE = b"cle privee factice de test\n"
KNOWN_HOSTS = "depot.example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFACTICE"


def _options_ssh(commande: str) -> tuple[Path, dict[str, str]]:
    mots = shlex.split(commande)
    assert mots[0] == "ssh"
    cle = Path(mots[mots.index("-i") + 1])
    options = dict(mots[i + 1].split("=", 1) for i, mot in enumerate(mots) if mot == "-o")
    return cle, options


def test_en_ssh_la_cle_est_decodee_et_l_hote_epingle(tmp_path):
    env = environnement_git(
        "git@depot.example.com:emploi.git",
        deploy_key_base64=base64.b64encode(CLE).decode(),
        known_hosts=KNOWN_HOSTS,
        dossier=tmp_path,
        connect_timeout=15,
    )

    cle, options = _options_ssh(env["GIT_SSH_COMMAND"])
    assert cle.read_bytes() == CLE
    assert cle.stat().st_mode & 0o777 == 0o600
    assert options["StrictHostKeyChecking"] == "yes"
    assert Path(options["UserKnownHostsFile"]).read_text().strip() == KNOWN_HOSTS
    assert options["IdentitiesOnly"] == "yes"
    assert options["ConnectTimeout"] == "15"


@pytest.mark.parametrize(
    ("deploy_key", "known_hosts", "manque"),
    [
        (base64.b64encode(CLE).decode(), None, "DEPOT_KNOWN_HOSTS"),
        (None, KNOWN_HOSTS, "DEPOT_DEPLOY_KEY"),
    ],
)
def test_en_ssh_sans_known_hosts_ni_cle_le_service_refuse_de_demarrer(
    deploy_key, known_hosts, manque, tmp_path
):
    with pytest.raises(ConfigurationSshIncomplete, match=manque):
        environnement_git(
            "ssh://git@depot.example.com/emploi.git",
            deploy_key_base64=deploy_key,
            known_hosts=known_hosts,
            dossier=tmp_path,
            connect_timeout=15,
        )


@pytest.mark.parametrize("distant", ["file:///srv/emploi.git", "/srv/emploi.git"])
def test_un_depot_local_n_a_besoin_ni_de_cle_ni_de_known_hosts(distant, tmp_path):
    env = environnement_git(
        distant, deploy_key_base64=None, known_hosts=None, dossier=tmp_path, connect_timeout=15
    )

    assert env == {}
    assert not list(tmp_path.iterdir())


def test_la_compilation_du_service_depot_se_regle_par_l_environnement(monkeypatch):
    monkeypatch.setenv("DEPOT_CHEMINS_TEX", '["/opt/tex/altacv", "/opt/tex/autres"]')
    monkeypatch.setenv("DEPOT_DELAI_COMPILATION", "60")

    config = config_compilation(Settings(_env_file=None))

    assert config.chemins_tex == (Path("/opt/tex/altacv"), Path("/opt/tex/autres"))
    assert config.delai == 60
    assert config.templates_lettre == ("template", "template_v2")


def test_par_defaut_la_compilation_garde_les_reglages_du_service_depot():
    assert config_compilation(Settings(_env_file=None)) == ConfigCompilation()
