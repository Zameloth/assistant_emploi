"""Les ports d'extraction simulés des tests d'API qui enregistrent une Offre."""

from assistant_emploi.collecte.extraction import IndicesPage, OffreExtraite
from assistant_emploi.collecte.page import Page


class ExtracteurSimule:
    """Rend l'Offre donnée, ou lève l'exception donnée ; garde les textes reçus."""

    def __init__(self, offre: OffreExtraite | Exception | None = None):
        self._offre = offre or OffreExtraite()
        self.textes: list[str] = []
        self.indices: list[IndicesPage | None] = []

    async def extraire(self, texte: str, indices: IndicesPage | None = None) -> OffreExtraite:
        self.textes.append(texte)
        self.indices.append(indices)
        if isinstance(self._offre, Exception):
            raise self._offre
        return self._offre


class PagesSimulees:
    """Rend la page donnée (un texte, ou une `Page`), ou lève l'exception donnée."""

    def __init__(self, page: str | Page | Exception = "Texte de la page" * 20):
        self._page = Page(page) if isinstance(page, str) else page
        self.urls: list[str] = []

    async def recuperer(self, url: str) -> Page:
        self.urls.append(url)
        if isinstance(self._page, Exception):
            raise self._page
        return self._page
