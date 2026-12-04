"""Démarrage du service Dépôt : l'environnement git tiré des réglages (deploy key, known_hosts)."""

import base64
import os
import shlex
from pathlib import Path

from assistant_emploi.config import Settings
from assistant_emploi.depot.compilation import ConfigCompilation


def config_compilation(settings: Settings) -> ConfigCompilation:
    """La compilation LaTeX du service Dépôt, réglée par `DEPOT_CHEMINS_TEX` et
    `DEPOT_DELAI_COMPILATION` ; les templates acceptés restent ceux du code."""
    return ConfigCompilation(
        chemins_tex=tuple(settings.depot_chemins_tex), delai=settings.depot_delai_compilation
    )


class ConfigurationSshIncomplete(ValueError):
    """Un Dépôt distant en SSH exige la deploy key et la ligne known_hosts de l'hôte."""


def _local(distant: str) -> bool:
    return distant.startswith("file://") or Path(distant).is_absolute()


def environnement_git(
    distant: str,
    *,
    deploy_key_base64: str | None,
    known_hosts: str | None,
    dossier: Path,
    connect_timeout: int,
) -> dict[str, str]:
    """Les variables d'environnement de git pour joindre `distant`.

    En SSH, la deploy key (clé privée encodée en base64) et la ligne known_hosts sont écrites
    dans `dossier`, la clé en 0600, et l'hôte est vérifié strictement : sans elles, lève
    `ConfigurationSshIncomplete` plutôt que de faire confiance au premier contact. Un dépôt
    local (`file://` ou chemin absolu, pour les tests) n'en a pas besoin.
    """
    if _local(distant):
        return {}
    if not known_hosts:
        raise ConfigurationSshIncomplete(
            "DEPOT_KNOWN_HOSTS manque : la ligne known_hosts de l'hôte du Dépôt emploi"
        )
    if not deploy_key_base64:
        raise ConfigurationSshIncomplete("DEPOT_DEPLOY_KEY manque : la deploy key en base64")
    cle = dossier / "deploy_key"
    descripteur = os.open(cle, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descripteur, "wb") as fichier:
        fichier.write(base64.b64decode(deploy_key_base64, validate=True))
    hotes = dossier / "known_hosts"
    hotes.write_text(f"{known_hosts.strip()}\n", encoding="utf-8")
    commande = [
        "ssh",
        "-i",
        str(cle),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={hotes}",
        "-o",
        f"ConnectTimeout={connect_timeout}",
    ]
    return {"GIT_SSH_COMMAND": shlex.join(commande)}
