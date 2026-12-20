"""L'application procrastinate du `pilote` : il ne prend que les ordres de la file
`navigateur`, le seul container qui joint le CDP de neko."""

import asyncio
import logging
import os
from collections.abc import Callable
from urllib.parse import urlsplit

from procrastinate import App, BaseConnector, RetryStrategy

from assistant_emploi.navigateur.port import AucunePageOuverte, Cdp, CdpIndisponible, OngletFerme
from assistant_emploi.travaux import (
    FILE_NAVIGATEUR,
    NOM_TRAVAIL_FERMER_ONGLET,
    NOM_TRAVAIL_LIRE_PAGE,
    NOM_TRAVAIL_OUVRIR_OFFRE,
    mettre_en_file_onglet_ouvert,
    mettre_en_file_questions_page,
)

logger = logging.getLogger(__name__)

REPRISE_CDP = RetryStrategy(max_attempts=4, exponential_wait=5, retry_exceptions={CdpIndisponible})
"""Neko qui démarre ou redémarre Chromium : l'ordre est repris après 5 s, 25 s puis 2 min."""

REPLI_ONGLET_FERME = "Onglet actif lu : l'onglet de cette Candidature est fermé."
REPLI_SANS_ONGLET = "Onglet actif lu : aucun onglet n'a été ouvert pour cette Candidature."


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
    ouverts: dict[str, str] = {}
    """Le dernier onglet ouvert par ce pilote pour chaque Candidature. Il prend ses ordres un par
    un, dans l'ordre : une lecture demandée juste après « Ouvrir » trouve ici l'onglet que le
    worker n'a pas encore retenu (l'ordre, lui, porte ce qui était retenu à la demande)."""

    @app.task(name=NOM_TRAVAIL_OUVRIR_OFFRE, retry=REPRISE_CDP)
    async def ouvrir_offre(url: str, dossier: str | None = None, onglet: str | None = None) -> None:
        # Le CDP voit tout le navigateur : seul un lien web s'ouvre, jamais file:// ni chrome://.
        parties = urlsplit(url)
        if parties.scheme not in ("http", "https") or not parties.netloc:
            raise OrdreRefuse(f"URL refusée : {url!r}")
        existant = ouverts.get(dossier, onglet) if dossier is not None else None
        if existant is not None and await cdp.activer_onglet(existant):
            return  # l'onglet de la Candidature est encore ouvert : il est remis devant
        nouveau = await cdp.creer_onglet(url)
        if dossier is not None:
            ouverts[dossier] = nouveau
            # Retenu en base par le worker : le lien survit à un redémarrage du pilote.
            await mettre_en_file_onglet_ouvert(app, dossier, nouveau)

    @app.task(name=NOM_TRAVAIL_LIRE_PAGE)
    async def lire_page(dossier: str, onglet: str | None = None) -> None:
        # Sans reprise : Théo est devant la page et relance la lecture lui-même ; l'échec est
        # noté tout de suite dans son formulaire.
        onglet = ouverts.get(dossier, onglet)
        repli = REPLI_SANS_ONGLET if onglet is None else None
        try:
            try:
                page = await cdp.lire_page(onglet)
            except OngletFerme:
                repli = REPLI_ONGLET_FERME
                page = await cdp.lire_page()
        except AucunePageOuverte:
            if onglet is not None and repli is None:
                erreur = "L'onglet de cette Candidature n'affiche pas de page web."
            else:
                erreur = "Aucune page web n'est ouverte dans le navigateur supervisé."
        except CdpIndisponible as panne:
            logger.warning("lecture de la page impossible : %s", panne)
            erreur = "Le navigateur supervisé ne répond pas : réessayez dans un instant."
        else:
            await mettre_en_file_questions_page(
                app, dossier, page=page.model_dump(mode="json"), repli=repli
            )
            return
        await mettre_en_file_questions_page(app, dossier, erreur=erreur)

    @app.task(name=NOM_TRAVAIL_FERMER_ONGLET, retry=REPRISE_CDP)
    async def fermer_onglet(onglet: str) -> None:
        # `onglet` ne vient que d'un `creer_onglet` du pilote, retenu pour la Candidature : un
        # onglet ouvert à la main par Théo n'a jamais d'ordre de fermeture.
        await cdp.fermer_onglet(onglet)
        for dossier in [d for d, o in ouverts.items() if o == onglet]:
            del ouverts[dossier]

    return app


async def executer(
    app: App,
    cdp: Cdp,
    *,
    intervalle: float,
    echecs_max: int,
    sortie: Callable[[int], object] = os._exit,
) -> int:
    """Fait tourner le pilote : le worker de la file `navigateur` et la veille du CDP. Renvoie le
    code de sortie du processus : 0 à l'arrêt demandé, 1 si le worker ou la veille tombe, cause
    journalisée. Quand le CDP est perdu, `sortie(1)` termine le processus sans attendre le worker
    (sur l'ancien réseau de neko, Postgres ne répond plus non plus : son arrêt ne finirait pas)."""
    async with app.open_async():
        travail = asyncio.create_task(app.run_worker_async(queues=[FILE_NAVIGATEUR]))
        veille = asyncio.create_task(veiller(cdp, intervalle=intervalle, echecs_max=echecs_max))
        await asyncio.wait({travail, veille}, return_when=asyncio.FIRST_COMPLETED)
        code = 0
        for tache, nom in ((veille, "veille du CDP"), (travail, "worker")):
            if not tache.done():
                continue
            erreur = tache.exception()
            if isinstance(erreur, NavigateurPerdu):
                logger.error("CDP injoignable : sortie, Docker relance le pilote sur neko")
                logging.shutdown()
                sortie(1)
                return 1
            if erreur is not None:
                logger.error("%s arrêté sur une exception", nom, exc_info=erreur)
                code = 1
        for tache in (travail, veille):
            tache.cancel()
        await asyncio.wait({travail, veille}, timeout=5)
    return code
