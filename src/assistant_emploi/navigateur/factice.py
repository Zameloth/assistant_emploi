"""Adaptateur factice du port `Cdp` : il note les onglets ouverts et rend la page donnée."""

from assistant_emploi.navigateur.port import AucunePageOuverte, CdpIndisponible, PageLue


class CdpFactice:
    def __init__(
        self,
        *,
        en_panne: bool = False,
        joignable: list[bool] | None = None,
        page: PageLue | None = None,
    ) -> None:
        """`joignable` : les réponses successives de `joignable()` ; épuisées, il répond oui
        (ou non, si `en_panne`). `page` : l'onglet actif ; sans elle, aucune page n'est
        ouverte."""
        self._en_panne = en_panne
        self._page = page
        self.lectures = 0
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

    async def lire_page(self) -> PageLue:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        self.lectures += 1
        if self._page is None:
            raise AucunePageOuverte("aucun onglet web")
        return self._page
