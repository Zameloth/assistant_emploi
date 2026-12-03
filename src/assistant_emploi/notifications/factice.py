"""Adaptateur factice du port `Push` : un journal en mémoire."""

from dataclasses import dataclass

from assistant_emploi.notifications.port import AbonnementExpire, Destinataire, Notification


@dataclass(frozen=True)
class Envoi:
    destinataire: Destinataire
    notification: Notification


class PushFactice:
    def __init__(self) -> None:
        self.envoyees: list[Envoi] = []
        self._expires: set[str] = set()

    def expirer(self, endpoint: str) -> None:
        """Simule un abonnement que le service de push a oublié (410)."""
        self._expires.add(endpoint)

    def envoyer(self, destinataire: Destinataire, notification: Notification) -> None:
        if destinataire.endpoint in self._expires:
            raise AbonnementExpire(destinataire.endpoint)
        self.envoyees.append(Envoi(destinataire, notification))
