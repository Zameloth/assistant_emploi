"""Ce que web et worker partagent de la file de travaux : le nom des travaux et la connexion."""

from procrastinate import App, PsycopgConnector
from sqlalchemy.engine import make_url

NOM_TRAVAIL_DEMO = "demo.saluer"
NOM_TRAVAIL_ADEQUATION = "adequation.evaluer"
"""Évalue une Offre canonique (Pré-tri puis Adéquation complète) ; argument : `offre_id`."""


def connector_depuis_url(database_url: str) -> PsycopgConnector:
    conninfo = make_url(database_url).set(drivername="postgresql")
    return PsycopgConnector(conninfo=conninfo.render_as_string(hide_password=False))


async def mettre_en_file_adequation(job_queue: App, offre_id: int) -> int:
    """Met en file l'Adéquation d'une Offre ; le travail est idempotent (une Offre déjà évaluée
    garde son Adéquation). Renvoie l'identifiant du travail."""
    return await job_queue.configure_task(name=NOM_TRAVAIL_ADEQUATION).defer_async(
        offre_id=offre_id
    )


def job_queue_depuis_url(database_url: str) -> App:
    """Côté web : une application procrastinate sans tâches, qui ne fait que mettre en file."""
    return App(connector=connector_depuis_url(database_url))
