"""Reprise des travaux abandonnés par un worker mort.

procrastinate laisse en `doing` le travail d'un worker qui ne donne plus de heartbeat : on le
remet en file. Les travaux doivent donc être idempotents (ils peuvent s'exécuter deux fois).
"""

from procrastinate import App

# Au-delà de ce délai sans heartbeat (10 s d'intervalle côté worker), un worker est mort.
DELAI_HEARTBEAT_WORKER = 30


async def reprendre_travaux_abandonnes(app: App) -> int:
    abandonnes = list(
        await app.job_manager.get_stalled_jobs(seconds_since_heartbeat=DELAI_HEARTBEAT_WORKER)
    )
    for travail in abandonnes:
        await app.job_manager.retry_job(travail)
    return len(abandonnes)
