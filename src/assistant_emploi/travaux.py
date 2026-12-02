"""Ce que web et worker partagent de la file de travaux : le nom des travaux et la connexion."""

from procrastinate import App, PsycopgConnector
from sqlalchemy.engine import make_url

NOM_TRAVAIL_DEMO = "demo.saluer"


def connector_depuis_url(database_url: str) -> PsycopgConnector:
    conninfo = make_url(database_url).set(drivername="postgresql")
    return PsycopgConnector(conninfo=conninfo.render_as_string(hide_password=False))


def job_queue_depuis_url(database_url: str) -> App:
    """Côté web : une application procrastinate sans tâches, qui ne fait que mettre en file."""
    return App(connector=connector_depuis_url(database_url))
