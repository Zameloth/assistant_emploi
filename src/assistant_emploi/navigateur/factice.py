"""Adaptateur factice du port `Cdp` : il note les onglets ouverts."""

from assistant_emploi.navigateur.port import CdpIndisponible


class CdpFactice:
    def __init__(self, *, en_panne: bool = False, joignable: list[bool] | None = None) -> None:
        """`joignable` : les réponses successives de `joignable()` ; épuisées, il répond oui
        (ou non, si `en_panne`)."""
        self._en_panne = en_panne
        self._joignable = list(joignable or [])
        self.onglets: list[str] = []
        self.sondes = 0

    async def joignable(self) -> bool:
        self.sondes += 1
        if self._joignable:
            return self._joignable.pop(0)
        return not self._en_panne

    async def creer_onglet(self, url: str) -> str:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        self.onglets.append(url)
        return f"onglet-{len(self.onglets)}"
