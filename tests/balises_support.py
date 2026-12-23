"""Lire un message envoyé au modèle (#121) : le contenu tiers y est entre ses balises."""

import re


def entre_balises(message: str, nom: str) -> list[str]:
    """Le contenu de chaque bloc `<nom>…</nom>` du message, dans l'ordre."""
    return re.findall(rf"<{nom}>\n(.*?)\n</{nom}>", message, re.DOTALL)
