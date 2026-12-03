"""Validation de l'endpoint d'un abonnement Web Push.

Le serveur POSTe vers cet endpoint, que le client fournit : sans contrôle, c'est un SSRF. On
n'accepte que HTTPS sur les hôtes des services de push des navigateurs (liste configurable).
"""

from fnmatch import fnmatchcase
from urllib.parse import urlsplit

LONGUEUR_MAX = 2048


def hotes_depuis(valeur: str) -> list[str]:
    return [hote.strip().lower() for hote in valeur.split(",") if hote.strip()]


def endpoint_autorise(endpoint: str, hotes_autorises: list[str]) -> bool:
    if len(endpoint) > LONGUEUR_MAX:
        return False
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError:
        return False
    hote = (url.hostname or "").lower()
    if url.scheme != "https" or url.username or url.password or port not in (None, 443):
        return False
    return any(fnmatchcase(hote, modele) for modele in hotes_autorises)
