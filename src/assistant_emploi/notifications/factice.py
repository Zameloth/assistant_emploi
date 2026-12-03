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
        self._erreurs: dict[str, Exception] = {}

    def expirer(self, endpoint: str) -> None:
        """Simule un abonnement que le service de push a oublié (410)."""
        self._expires.add(endpoint)

    def echouer(self, endpoint: str, erreur: Exception) -> None:
        """Simule une panne (réseau, 5xx…) sur un appareil : `envoyer` lève `erreur`."""
        self._erreurs[endpoint] = erreur

    def envoyer(self, destinataire: Destinataire, notification: Notification) -> None:
        if destinataire.endpoint in self._expires:
            raise AbonnementExpire(destinataire.endpoint)
        if destinataire.endpoint in self._erreurs:
            raise self._erreurs[destinataire.endpoint]
        self.envoyees.append(Envoi(destinataire, notification))
