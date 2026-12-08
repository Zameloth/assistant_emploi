"""L'application procrastinate du `pilote` : il ne prend que les ordres de la file
`navigateur`, le seul container qui joint le CDP de neko."""

import asyncio
from urllib.parse import urlsplit

from procrastinate import App, BaseConnector, RetryStrategy

from assistant_emploi.navigateur.port import Cdp, CdpIndisponible
from assistant_emploi.travaux import NOM_TRAVAIL_OUVRIR_OFFRE

REPRISE_CDP = RetryStrategy(max_attempts=4, exponential_wait=5, retry_exceptions={CdpIndisponible})
"""Neko qui démarre ou redémarre Chromium : l'ordre est repris après 5 s, 25 s puis 2 min."""


class OrdreRefuse(ValueError):
    """Un ordre que le pilote n'exécute pas (il ne sera pas réessayé)."""


class NavigateurPerdu(RuntimeError):
    """Le CDP ne répond plus depuis trop longtemps."""


async def veiller(cdp: Cdp, *, intervalle: float, echecs_max: int) -> None:
    """Rend la main en levant `NavigateurPerdu` après `echecs_max` sondes ratées de suite.

    Quand neko est recréé ou redémarré, `pilote` reste sur l'ancien réseau (CDP refusé,
    postgres non résolu) : il sort alors, et sa politique de redémarrage le relance sur le
    réseau courant de neko."""
    echecs = 0
    while True:
        echecs = 0 if await cdp.joignable() else echecs + 1
        if echecs >= echecs_max:
            raise NavigateurPerdu(f"CDP injoignable après {echecs} sondes")
        await asyncio.sleep(intervalle)


def construire_app(connector: BaseConnector, cdp: Cdp) -> App:
    app = App(connector=connector)

    @app.task(name=NOM_TRAVAIL_OUVRIR_OFFRE, retry=REPRISE_CDP)
    async def ouvrir_offre(url: str) -> None:
        # Le CDP voit tout le navigateur : seul un lien web s'ouvre, jamais file:// ni chrome://.
        parties = urlsplit(url)
        if parties.scheme not in ("http", "https") or not parties.netloc:
            raise OrdreRefuse(f"URL refusée : {url!r}")
        await cdp.creer_onglet(url)

    return app
