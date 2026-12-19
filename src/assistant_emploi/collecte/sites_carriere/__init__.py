"""Endpoints de site carrière des grands groupes (Workday CXS, Capgemini) et leurs règles de
politesse (`docs/collecte/politesse.md`)."""

from collections.abc import Callable

from sqlalchemy import Engine

from assistant_emploi.collecte.sites_carriere.capgemini import Capgemini
from assistant_emploi.collecte.sites_carriere.politesse import (
    BlocagesEnBase,
    ClientPoli,
    TransportHttpxSite,
)
from assistant_emploi.collecte.sites_carriere.port import SiteCarriere
from assistant_emploi.collecte.sites_carriere.workday import WorkdayCxs


def client_poli(engine: Engine | Callable[[], Engine]) -> ClientPoli:
    """Le client réel des sites carrière, ses blocages en base. Un par processus : l'espacement
    des requêtes et le cache des robots.txt sont les siens."""
    return ClientPoli(TransportHttpxSite(), BlocagesEnBase(engine))


def lecteurs_de_sites(client: ClientPoli) -> dict[str, SiteCarriere]:
    """Les lecteurs par format d'`entreprises_cibles.yaml` ; `jibe` et `rss` n'en ont pas encore."""
    return {"workday_cxs": WorkdayCxs(client), "capgemini": Capgemini(client)}


def workday_par_lien(client: ClientPoli) -> dict[str, WorkdayCxs]:
    """L'entrée Workday du registre de l'enrichissement par lien (`recuperer_par_lien`)."""
    return {"workday": WorkdayCxs(client)}
