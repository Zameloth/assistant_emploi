"""Reprise des travaux abandonnés par un worker mort.

procrastinate laisse en `doing` le travail d'un worker qui ne donne plus de heartbeat : on le
remet en file. Les travaux doivent donc être idempotents (ils peuvent s'exécuter deux fois).
"""

import logging

from procrastinate import App

from assistant_emploi.config import Settings

logger = logging.getLogger(__name__)


async def reprendre_travaux_abandonnes(app: App, delai_worker_mort: float | None = None) -> int:
    """Remet en file les travaux des workers muets depuis `delai_worker_mort` secondes
    (`Settings` par défaut) ; renvoie le nombre de travaux repris."""
    if delai_worker_mort is None:
        delai_worker_mort = Settings().delai_worker_mort
    abandonnes = list(
        await app.job_manager.get_stalled_jobs(seconds_since_heartbeat=delai_worker_mort)
    )
    repris = 0
    for travail in abandonnes:
        try:
            await app.job_manager.retry_job(travail)
        except Exception:
            # Une reprise concurrente (autre worker, cron) a pu passer avant nous.
            logger.exception("Reprise impossible du travail %s", travail.id)
        else:
            repris += 1
    return repris
