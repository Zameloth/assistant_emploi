"""Endpoints de site carrière des grands groupes (Workday CXS ; Capgemini en attente de #117) et
leurs règles de politesse (`docs/collecte/politesse.md`)."""

from collections.abc import Callable

from sqlalchemy import Engine

from assistant_emploi.collecte.ats.adaptateurs import registre_ats
from assistant_emploi.collecte.ats.client import Client
from assistant_emploi.collecte.ats.enrichissement import RegistreAts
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
    """Les lecteurs branchés au polling, par format d'`entreprises_cibles.yaml`. `capgemini`,
    `jibe` et `rss` attendent #117 (le lecteur Capgemini existe, mais son API ne trie pas par
    nouveauté : l'arrêt aux Offres connues en manquerait)."""
    return {"workday_cxs": WorkdayCxs(client)}


def registre_par_lien(client_ats: Client, client_site: ClientPoli) -> RegistreAts:
    """Le registre de l'enrichissement par lien (`recuperer_par_lien`) : les API publiques des ATS,
    et Workday CXS sous les règles de politesse des sites carrière."""
    return {**registre_ats(client_ats), "workday": WorkdayCxs(client_site)}
