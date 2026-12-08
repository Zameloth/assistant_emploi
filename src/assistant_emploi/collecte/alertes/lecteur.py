"""L'interface d'un lecteur d'alertes : ce qu'il reçoit (le message stocké) et ce qu'il rend
(les Offres vues). Un lecteur est une fonction pure, sans base ni réseau : chaque Source
(LinkedIn, Indeed, France Travail…) a le sien, choisi par l'expéditeur exact du message."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from assistant_emploi.collecte.vocabulaire import INCONNUS, ChampsCollectes

Mention = Literal["recrutement_actif", "candidature_simplifiee"]
"""Ce que l'email d'alerte dit de l'Offre en plus de ses champs, gardé sur l'Apparition :
`candidature_simplifiee` annonce que l'Envoi passera par la vue Envoi (formulaire de la Source)."""


@dataclass(frozen=True)
class MessageAlerte:
    """Le message stocké par la Relève, tel qu'un lecteur le lit."""

    expediteur: str
    objet: str
    recu_le: datetime
    """La date du message (avec son fuseau) : la date de l'Apparition, et la référence d'une
    ancienneté relative (« il y a 3 jours »)."""
    corps: str | None
    corps_html: str | None


@dataclass(frozen=True)
class OffreVue:
    """Une Offre telle que l'email d'alerte la montre ; elle passera par `enregistrer_offre`."""

    titre: str
    entreprise: str
    lieu: str = ""
    """Le lieu tel que l'email l'écrit (« Paris », « Lyon 3e - 69 »), sans le mode de travail."""
    url: str | None = None
    """L'URL de l'Offre, sans paramètre de suivi : elle porte l'ID de la Source (clé de
    déduplication, voir `analyser_url`)."""
    collectes: ChampsCollectes = INCONNUS
    """Le contrat et le télétravail quand l'email les donne."""
    texte: str | None = None
    """Le texte partiel de l'Offre (extrait de description) quand l'email en donne un."""
    mentions: tuple[Mention, ...] = ()


LireAlerte = Callable[[MessageAlerte], list[OffreVue]]
"""Un lecteur : il lève une exception sur un email qu'il ne comprend pas."""
