"""Ce que les tâches et travaux du worker partagent du processus : le port `Push`, l'horloge, le
service Dépôt, le Socle LLM, le client des ATS, les pages LinkedIn, la session de base. Les tests
en substituent les fonctions (`monkeypatch.setattr(processus, ...)`)."""

import asyncio
from collections.abc import Callable
from functools import cache

from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.client import Client, ClientRegule, TransportHttpx
from assistant_emploi.collecte.linkedin_texte import PagesLinkedIn, PagesLinkedInHttp
from assistant_emploi.collecte.sites_carriere import client_poli
from assistant_emploi.collecte.sites_carriere.politesse import ClientPoli
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import SocleLLM
from assistant_emploi.notifications.port import Push
from assistant_emploi.notifications.reglages import depuis_reglages as push_depuis_reglages
from assistant_emploi.redaction.donnees_personnelles import pseudonymes_du_depot


class PushNonConfigure(RuntimeError):
    """Rien ne peut partir : VAPID_PRIVATE_KEY ou VAPID_SUJET manque au worker."""


@cache
def push_du_processus() -> Push:
    """Le port `Push` du processus ; lève `PushNonConfigure` sans clés VAPID, pour que la tâche
    ou le travail échoue plutôt que de se croire envoyé."""
    push = push_depuis_reglages(Settings())
    if push is None:
        raise PushNonConfigure("Web Push non configuré (VAPID_PRIVATE_KEY, VAPID_SUJET)")
    return push


def horloge_du_processus() -> Horloge:
    return HorlogeReelle()


@cache
def depot_du_processus() -> Depot:
    """Le client du service Dépôt du processus (une connexion réutilisée de passage en passage)."""
    return client_depot(Settings())


@cache
def socle_du_processus() -> SocleLLM:
    """Le Socle LLM du processus, d'après les réglages (`LLM_MODE`) : un seul pour tous les
    travaux et tâches du worker."""
    return SocleLLM.depuis_reglages(
        Settings(), get_engine(), pseudonymes=pseudonymes_du_depot(depot_du_processus())
    )


@cache
def client_ats_du_processus() -> Client:
    """Le client des API publiques des ATS du processus (appels espacés par ATS)."""
    return ClientRegule(TransportHttpx())


@cache
def client_site_du_processus() -> ClientPoli:
    """Le client poli des sites carrière du processus, partagé par le polling et l'enrichissement
    par lien : un seul espacement par hôte et un seul cache des robots.txt pour tout le worker."""
    return client_poli(get_engine)  # lu à l’usage : le moteur du processus, même en test


@cache
def pages_linkedin_du_processus() -> PagesLinkedIn:
    """Les pages publiques LinkedIn du processus, partagées par le pipeline d'Adéquation et le
    rattrapage nocturne : un seul lecteur, donc un seul délai entre deux requêtes pour tout le
    worker."""
    return PagesLinkedInHttp.pour_linkedin(delai=Settings().linkedin_delai_lectures)


async def en_session[T](travail: Callable[[Session], T]) -> T:
    """Exécute `travail` dans un fil, dans une transaction que la sortie valide."""

    def executer() -> T:
        with Session(get_engine()) as session, session.begin():
            return travail(session)

    return await asyncio.to_thread(executer)
