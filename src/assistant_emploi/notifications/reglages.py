"""Fabrique du port `Push` depuis la configuration, partagée par web et le worker."""

from assistant_emploi.config import Settings
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Push
from assistant_emploi.notifications.webpush import PushWebPush


def depuis_reglages(settings: Settings) -> Push | None:
    """Le mode `demo` n'envoie jamais rien au réseau (ADR 0003), clés VAPID ou non. Sans clés
    ni sujet, `None` : le push n'est pas configuré."""
    if settings.auth_mode == "demo":
        return PushFactice()
    if settings.vapid_private_key is None or settings.vapid_sujet is None:
        return None
    return PushWebPush(settings.vapid_private_key.get_secret_value(), settings.vapid_sujet)
