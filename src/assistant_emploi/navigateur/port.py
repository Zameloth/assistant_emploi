"""Le port du navigateur supervisé : ce que le `pilote` lui demande par le CDP."""

from typing import Protocol


class CdpIndisponible(RuntimeError):
    """Le navigateur est injoignable, ou refuse la commande."""


class Cdp(Protocol):
    async def creer_onglet(self, url: str) -> str:
        """Ouvre `url` dans un nouvel onglet (`Target.createTarget`) ; renvoie son `targetId`.
        Lève `CdpIndisponible`."""
        ...

    async def joignable(self) -> bool:
        """Le CDP répond-il ? Faux, sans exception, si le navigateur est injoignable."""
        ...
