"""Port `Push` : envoyer une notification à un appareil abonné.

Les modules qui notifient (Digest, Alerte immédiate, Dossier prêt, Relance…) passent par
`service.envoyer_a_tous`, jamais par le port directement.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Notification:
    titre: str
    corps: str
    url: str
    """Route profonde de la SPA (ex. `/offres/12`), ouverte au clic sur la notification."""


@dataclass(frozen=True)
class Destinataire:
    """Un abonnement Web Push : l'endpoint du service de push et les clés de chiffrement."""

    endpoint: str
    p256dh: str
    auth: str


class AbonnementExpire(Exception):
    """Le service de push ne connaît plus l'abonnement (404 ou 410) : il faut le purger."""


class Push(Protocol):
    def envoyer(self, destinataire: Destinataire, notification: Notification) -> None:
        """Lève `AbonnementExpire` si l'abonnement n'existe plus ; toute autre erreur remonte."""
        ...
