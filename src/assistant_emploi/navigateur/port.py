"""Le port du navigateur supervisé : ce que le `pilote` lui demande par le CDP."""

from typing import Protocol


class Cdp(Protocol):
    async def creer_onglet(self, url: str) -> str:
        """Ouvre `url` dans un nouvel onglet (`Target.createTarget`) ; renvoie son `targetId`."""
        ...
