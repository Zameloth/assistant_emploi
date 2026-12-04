"""Port `Messagerie` : lire les dossiers de la boîte mail de Théo, par UID croissant.

L'adaptateur réel parle IMAP à Proton Bridge ; le factice lit des `.eml` synthétiques. La relève
(`releve.relever`) passe par ce port et ne connaît ni IMAP ni Bridge.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

BOITE_DE_RECEPTION = "INBOX"
ALERTES = "Folders/Alertes"
ENVOYES = "Sent"
DOSSIERS_RELEVES = (BOITE_DE_RECEPTION, ALERTES, ENVOYES)
"""Les dossiers IMAP relevés, avec les noms que Proton Bridge expose."""


class MessagerieInjoignable(Exception):
    """Bridge est arrêté, injoignable, non connecté ou mal configuré : la relève échoue."""


@dataclass(frozen=True)
class MessageBrut:
    """Un message tel que le dossier le porte, sans interprétation."""

    uid: int
    message_id: str | None
    expediteur: str
    """L'adresse seule, en minuscules."""
    destinataires: tuple[str, ...]
    objet: str
    recu_le: datetime
    corps: str
    """Le texte brut ; à défaut, le HTML tel quel."""


@dataclass(frozen=True)
class Lot:
    uidvalidity: int
    messages: tuple[MessageBrut, ...]


class Messagerie(Protocol):
    def lire(self, dossier: str, apres_uid: int) -> Lot:
        """Au plus un lot des messages de `dossier` dont l'UID dépasse `apres_uid`, par UID
        croissant (le lot suivant s'obtient avec le dernier UID rendu), et l'UIDVALIDITY
        courante du dossier. Lève `MessagerieInjoignable` si Bridge ne répond pas."""
        ...
