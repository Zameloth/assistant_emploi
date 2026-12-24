"""Port `Messagerie` : lire les dossiers de la boîte mail de l'utilisateur, par UID croissant.

L'adaptateur réel parle IMAP à Proton Bridge ; le factice lit des `.eml` synthétiques. La Relève
(`releve.relever`) passe par ce port et ne connaît ni IMAP ni Bridge.
"""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

BOITE_DE_RECEPTION = "INBOX"
ALERTES = "Folders/Alertes"
ENVOYES = "Sent"
DOSSIERS_RELEVES = (BOITE_DE_RECEPTION, ALERTES, ENVOYES)
"""Les dossiers IMAP relevés, avec les noms que Proton Bridge expose."""


class MessagerieInjoignable(Exception):
    """Bridge est arrêté, injoignable, non connecté ou mal configuré : la Relève échoue."""


@dataclass(frozen=True)
class MessageBrut:
    """Un message tel que le dossier le porte, sans interprétation."""

    uid: int
    message_id: str | None
    empreinte: str
    """Identité stable du message d'une UIDVALIDITY à l'autre : son Message-ID, à défaut un
    condensé de sa date, de son expéditeur, de ses destinataires et de son objet."""
    expediteur: str
    """L'adresse seule, en minuscules."""
    destinataires: tuple[str, ...]
    objet: str
    recu_le: datetime | None
    """`Date`, à défaut la date de réception du serveur ; `None` si ni l'une ni l'autre."""
    corps: str
    """Le texte brut ; à défaut, le texte tiré du HTML."""
    corps_html: str | None
    anomalie: str | None = None
    """Ce qui n'a pas pu être lu correctement (date, jeu de caractères…)."""


@dataclass(frozen=True)
class Lot:
    uidvalidity: int
    messages: tuple[MessageBrut, ...]


class Boite(Protocol):
    def lire(self, dossier: str, apres_uid: int) -> Lot:
        """Au plus un lot des messages de `dossier` dont l'UID dépasse `apres_uid`, par UID
        croissant (le lot suivant s'obtient avec le dernier UID rendu), et l'UIDVALIDITY
        courante du dossier. Lève `MessagerieInjoignable` si Bridge ne répond pas."""
        ...


class Messagerie(Protocol):
    def ouvrir(self) -> AbstractContextManager[Boite]:
        """Une connexion à la boîte, valable le temps d'une Relève. Lève `MessagerieInjoignable`
        si Bridge ne répond pas."""
        ...
