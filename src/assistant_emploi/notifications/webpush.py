"""Adaptateur réel du port `Push` : Web Push chiffré et signé VAPID, via `pywebpush`."""

import json

from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from assistant_emploi.notifications.port import AbonnementExpire, Destinataire, Notification

_STATUTS_EXPIRES = frozenset({404, 410})
_TIMEOUT_SECONDES = 10


class PushWebPush:
    def __init__(self, cle_privee: str, sujet: str) -> None:
        """`cle_privee` : clé VAPID brute en base64url (voir `notifications.vapid`) ;
        `sujet` : contact du serveur, `mailto:` ou `https:`, que le service de push peut joindre."""
        self._vapid = Vapid.from_raw(cle_privee.encode())
        self._sujet = sujet

    def envoyer(self, destinataire: Destinataire, notification: Notification) -> None:
        charge = json.dumps(
            {"titre": notification.titre, "corps": notification.corps, "url": notification.url}
        )
        try:
            webpush(
                subscription_info={
                    "endpoint": destinataire.endpoint,
                    "keys": {"p256dh": destinataire.p256dh, "auth": destinataire.auth},
                },
                data=charge,
                vapid_private_key=self._vapid,
                vapid_claims={"sub": self._sujet},
                ttl=notification.ttl,
                headers={"Urgency": notification.urgence},
                timeout=_TIMEOUT_SECONDES,
            )
        except WebPushException as erreur:
            if erreur.status_code in _STATUTS_EXPIRES:
                raise AbonnementExpire(destinataire.endpoint) from erreur
            raise
