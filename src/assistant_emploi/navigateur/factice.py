"""Adaptateur factice du port `Cdp` : il note les onglets ouverts."""

from assistant_emploi.navigateur.cdp import CdpIndisponible


class CdpFactice:
    def __init__(self, *, en_panne: bool = False) -> None:
        self._en_panne = en_panne
        self.onglets: list[str] = []

    async def creer_onglet(self, url: str) -> str:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        self.onglets.append(url)
        return f"onglet-{len(self.onglets)}"
