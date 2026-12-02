"""Processus du service Dépôt : clone au premier démarrage, pull périodique, API interne."""

import base64
import logging
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from assistant_emploi.config import Settings
from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.service import ServiceDepot

logger = logging.getLogger("assistant_emploi.depot")


def _environnement_ssh(deploy_key_base64: str, dossier: Path) -> dict[str, str]:
    """`GIT_SSH_COMMAND` qui utilise la deploy key, écrite en 0600 dans `dossier`."""
    cle = dossier / "deploy_key"
    cle.touch(mode=0o600)
    cle.write_bytes(base64.b64decode(deploy_key_base64))
    return {
        "GIT_SSH_COMMAND": (
            f"ssh -i {cle} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
            f" -o UserKnownHostsFile={dossier / 'known_hosts'}"
        )
    }


def _synchroniser_periodiquement(service: ServiceDepot, intervalle: float) -> None:
    while True:
        try:
            service.synchroniser()
        except Exception:
            logger.exception("Dépôt emploi : synchronisation échouée, nouvel essai plus tard")
        time.sleep(intervalle)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    if not settings.depot_distant:
        raise SystemExit("DEPOT_DISTANT manque : l'URL git du Dépôt emploi")
    deploy_key = settings.depot_deploy_key.get_secret_value() if settings.depot_deploy_key else ""
    with tempfile.TemporaryDirectory() as secrets:
        env = _environnement_ssh(deploy_key, Path(secrets)) if deploy_key else {}
        service = ServiceDepot.ouvrir(settings.depot_clone, settings.depot_distant, env)
        threading.Thread(
            target=_synchroniser_periodiquement,
            args=(service, settings.depot_intervalle_pull),
            daemon=True,
        ).start()
        uvicorn.run(create_app(service), host="0.0.0.0", port=8000)


main()
