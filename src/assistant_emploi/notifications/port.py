"""Port `Push` : envoyer une notification à un appareil abonné.

Les modules qui notifient (Digest, Alerte immédiate, Dossier prêt, Relance…) passent par
`service.envoyer_a_tous`, jamais par le port directement.
"""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Notification:
    titre: str
    corps: str
    url: str
    """Route profonde de la SPA (ex. `/offres/12`), ouverte au clic sur la notification."""
    ttl: int = 24 * 3600
    """Secondes pendant lesquelles le service de push garde le message si l'appareil est
    injoignable ; à 0, Apple jette le message aussitôt."""
    urgence: Literal["very-low", "low", "normal", "high"] = "normal"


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
