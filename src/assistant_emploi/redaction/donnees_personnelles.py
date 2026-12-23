"""Les données personnelles du candidat lues au Dépôt, pour la pseudonymisation du Socle LLM
(#120) : l'identité et les coordonnées de `profil.tex`, et les champs sensibles du Profil.

Usage : `SocleLLM.depuis_reglages(reglages, engine, pseudonymes=pseudonymes_du_depot(depot))`.
"""

import threading
import time
from collections.abc import Callable
from typing import get_args

from assistant_emploi.config import Settings
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.port import Depot
from assistant_emploi.llm.pseudonymes import DonneesPersonnelles, Pseudonymes, SourcePseudonymes
from assistant_emploi.redaction.champs_usuels import texte_de_macro
from assistant_emploi.texte import Langue

DUREE_DE_VIE_S = 600.0
"""Les Pseudonymes sont relus au Dépôt au plus toutes les 10 minutes."""


def donnees_personnelles(depot: Depot) -> DonneesPersonnelles:
    coordonnees = depot.coordonnees()
    nom_complet = texte_de_macro(coordonnees.nom) or ""
    prenom, _, nom = nom_complet.partition(" ")
    identite = DonneesPersonnelles(
        prenom=prenom or None,
        nom=nom.strip() or None,
        email=texte_de_macro(coordonnees.email),
        telephone=texte_de_macro(coordonnees.telephone),
        linkedin=texte_de_macro(coordonnees.linkedin),
        github=texte_de_macro(coordonnees.github),
    )
    profils = [depot.profil(langue) for langue in get_args(Langue)]
    return DonneesPersonnelles.depuis(identite, profils=profils)


def pseudonymes_du_depot(
    depot: Depot,
    *,
    duree_de_vie_s: float = DUREE_DE_VIE_S,
    maintenant: Callable[[], float] = time.monotonic,
) -> SourcePseudonymes:
    """Les Pseudonymes du Dépôt, relus quand ils ont vieilli. Un Dépôt injoignable fait échouer
    l'appel au LLM : sans eux, rien ne part."""
    verrou = threading.Lock()
    derniers: list[tuple[float, Pseudonymes]] = []

    def source() -> Pseudonymes:
        with verrou:
            if not derniers or maintenant() - derniers[0][0] > duree_de_vie_s:
                derniers[:] = [(maintenant(), Pseudonymes(donnees_personnelles(depot)))]
            return derniers[0][1]

    return source


def pseudonymes_des_reglages(reglages: Settings) -> SourcePseudonymes:
    """Les Pseudonymes du service Dépôt des réglages (`DEPOT_API_URL`)."""
    return pseudonymes_du_depot(client_depot(reglages))
