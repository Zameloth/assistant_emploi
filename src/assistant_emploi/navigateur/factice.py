"""Adaptateur factice du port `Cdp` : il note les onglets ouverts et rend la page donnée."""

from assistant_emploi.navigateur.port import (
    AucunePageOuverte,
    CdpIndisponible,
    OngletFerme,
    PageLue,
)
from assistant_emploi.navigateur.pre_remplissage import (
    MESSAGE_ATS_INCONNU,
    AtsInconnu,
    ChampPreRempli,
    PreRemplissage,
    ValeursDuDossier,
    reconnaitre_ats,
)


class CdpFactice:
    def __init__(
        self,
        *,
        en_panne: bool = False,
        joignable: list[bool] | None = None,
        page: PageLue | None = None,
        pages: dict[str, PageLue] | None = None,
        pre_remplissage: list[ChampPreRempli] | None = None,
    ) -> None:
        """`joignable` : les réponses successives de `joignable()` ; épuisées, il répond oui
        (ou non, si `en_panne`). `page` : l'onglet que l'utilisateur a ouvert à la main, affiché
        tant que l'app n'en ouvre pas d'autre ; sans elle, aucune page n'est ouverte. `pages` : ce
        qu'affiche un onglet ouvert par l'app, selon son URL. `pre_remplissage` : l'état des
        champs que rend un pré-remplissage réussi."""
        self._en_panne = en_panne
        self._page = page
        self._pages = pages or {}
        self.lectures = 0
        self._joignable = list(joignable or [])
        self.onglets: list[str] = []
        """Les URL ouvertes par `creer_onglet`, dans l'ordre."""
        self.ouverts: dict[str, str] = {}
        """Les onglets créés par l'app encore ouverts : `targetId` → URL."""
        self.fermes: list[str] = []
        """Les onglets fermés par `fermer_onglet`."""
        self.affiche: str | None = None
        """L'onglet de l'app affiché ; `None` quand c'est celui de l'utilisateur (`page`)."""
        self.sondes = 0
        self._champs_pre_remplis = pre_remplissage or []
        self.pre_remplissages: list[tuple[str | None, ValeursDuDossier]] = []
        """Les pré-remplissages faits : l'onglet demandé et les valeurs reçues."""

    async def joignable(self) -> bool:
        self.sondes += 1
        if self._joignable:
            return self._joignable.pop(0)
        return not self._en_panne

    async def creer_onglet(self, url: str) -> str:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        self.onglets.append(url)
        onglet = f"onglet-{len(self.onglets)}"
        self.ouverts[onglet] = url
        self.affiche = onglet
        return onglet

    async def lire_page(self, onglet: str | None = None) -> PageLue:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        self.lectures += 1
        return self._page_visee(onglet)

    def _page_visee(self, onglet: str | None) -> PageLue:
        """L'onglet `onglet`, ou à défaut l'onglet affiché, comme l'adaptateur réel."""
        if onglet is not None:
            if onglet not in self.ouverts:
                raise OngletFerme(onglet)
            if not self.ouverts[onglet].startswith(("http://", "https://")):
                raise AucunePageOuverte(f"{onglet} n'affiche pas une page web")
            return self._contenu(onglet)
        if self.affiche in self.ouverts:
            return self._contenu(self.affiche)
        if self._page is None:
            raise AucunePageOuverte("aucun onglet web")
        return self._page

    async def pre_remplir(self, onglet: str | None, valeurs: ValeursDuDossier) -> PreRemplissage:
        """Reconnaît l'ATS à l'URL de la page comme l'adaptateur réel (refus compris), sans
        rien remplir."""
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        page = self._page_visee(onglet)
        adaptateur = reconnaitre_ats(page.url)
        if adaptateur is None:
            raise AtsInconnu(MESSAGE_ATS_INCONNU)
        self.pre_remplissages.append((onglet, valeurs))
        return PreRemplissage(url=page.url, ats=adaptateur.nom, champs=self._champs_pre_remplis)

    async def activer_onglet(self, onglet: str) -> bool:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        if onglet not in self.ouverts:
            return False
        self.affiche = onglet
        return True

    async def fermer_onglet(self, onglet: str) -> None:
        if self._en_panne:
            raise CdpIndisponible("navigateur injoignable")
        if self.ouverts.pop(onglet, None) is not None:
            self.fermes.append(onglet)

    def fermer_a_la_main(self, onglet: str) -> None:
        """L'utilisateur ferme l'onglet lui-même."""
        del self.ouverts[onglet]

    def naviguer_a_la_main(self, onglet: str, url: str) -> None:
        """L'utilisateur navigue dans l'onglet : il garde son identifiant."""
        self.ouverts[onglet] = url

    def afficher_a_la_main(self, page: PageLue) -> None:
        """L'utilisateur ouvre et affiche un onglet lui-même."""
        self._page = page
        self.affiche = None

    def _contenu(self, onglet: str) -> PageLue:
        url = self.ouverts[onglet]
        return self._pages.get(url, PageLue(url=url, titre="", champs=[]))
