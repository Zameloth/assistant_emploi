"""Processus du service Dépôt : clone au premier démarrage, pull périodique, API interne."""

import logging
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from assistant_emploi.config import Settings
from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.demarrage import config_compilation, environnement_git
from assistant_emploi.depot.service import ServiceDepot

logger = logging.getLogger("assistant_emploi.depot")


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
    deploy_key = settings.depot_deploy_key.get_secret_value() if settings.depot_deploy_key else None
    with tempfile.TemporaryDirectory() as secrets:
        env = environnement_git(
            settings.depot_distant,
            deploy_key_base64=deploy_key,
            known_hosts=settings.depot_known_hosts,
            dossier=Path(secrets),
            connect_timeout=settings.depot_timeout_connexion_ssh,
        )
        service = ServiceDepot.ouvrir(
            settings.depot_clone,
            settings.depot_distant,
            env,
            settings.depot_timeout_git,
            compilation=config_compilation(settings),
        )
        threading.Thread(
            target=_synchroniser_periodiquement,
            args=(service, settings.depot_intervalle_pull),
            daemon=True,
        ).start()
        uvicorn.run(create_app(service), host="0.0.0.0", port=8000)


main()
