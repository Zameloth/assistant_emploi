"""Récupération d'une page web et réduction de son HTML en texte, pour une URL inconnue."""

import re
from html.parser import HTMLParser
from typing import Protocol
from urllib.parse import urlsplit

import httpx

_IGNORES = {"script", "style", "noscript", "svg", "template", "head"}
_BLOCS = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section",
    "article", "header", "footer", "nav", "main", "table", "dt", "dd", "pre", "blockquote",
}  # fmt: skip
_BRUIT = {"nav", "footer"}


class _Extracteur(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._morceaux: list[str] = []
        self._ignore = 0
        self._titre = False
        self.titre = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._titre = True
        if tag == "body":
            self._ignore = 0  # un <head> jamais fermé ne doit pas masquer toute la page
        if tag in _IGNORES | _BRUIT:
            self._ignore += 1
        if tag in _BLOCS:
            self._morceaux.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._titre = False
        if tag in _IGNORES | _BRUIT and self._ignore:
            self._ignore -= 1
        if tag in _BLOCS:
            self._morceaux.append("\n")

    def handle_data(self, data: str) -> None:
        if self._titre:
            self.titre += data
        elif not self._ignore:
            self._morceaux.append(data)

    def texte(self) -> str:
        lignes = (" ".join(ligne.split()) for ligne in "".join(self._morceaux).splitlines())
        return "\n".join(ligne for ligne in lignes if ligne)


def texte_de_page(html: str) -> str:
    """Le texte lisible d'une page : sans scripts, styles, navigation ni pied de page, un bloc
    par ligne, le titre de la page en tête (il donne souvent l'intitulé et l'entreprise)."""
    extracteur = _Extracteur()
    extracteur.feed(html)
    extracteur.close()
    corps = extracteur.texte()
    titre = " ".join(extracteur.titre.split())
    return f"{titre}\n{corps}" if titre and titre not in corps else corps


class PageInaccessible(Exception):
    """La page de l'URL n'a pas pu être lue ; le message dit pourquoi, pour l'utilisateur."""


class Pages(Protocol):
    """Port : le texte de la page d'une URL."""

    async def recuperer(self, url: str) -> str: ...


DELAI_PAR_DEFAUT = 10.0
TAILLE_MAX = 2_000_000


class PagesHttpx:
    """Adaptateur réel du port `Pages`, sur un client `httpx` (délai borné, redirections suivies)."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(
            timeout=DELAI_PAR_DEFAUT,
            follow_redirects=True,
            headers={"User-Agent": "assistant-emploi", "Accept": "text/html"},
        )

    async def recuperer(self, url: str) -> str:
        schema = urlsplit(url).scheme.lower()
        if schema not in {"http", "https"}:
            raise PageInaccessible(f"L'adresse {url} n'est pas une URL http(s).")
        hote = urlsplit(url).hostname or url
        try:
            reponse = await self._client.get(url)
        except httpx.TimeoutException as erreur:
            raise PageInaccessible(
                f"Le délai est dépassé en lisant la page de {hote}."
            ) from erreur
        except httpx.HTTPError as erreur:
            raise PageInaccessible(
                f"La page de {hote} est injoignable ({type(erreur).__name__})."
            ) from erreur
        if reponse.status_code >= 400:
            raise PageInaccessible(f"{hote} a répondu {reponse.status_code} pour cette page.")
        type_contenu = reponse.headers.get("content-type", "text/html").lower()
        if "html" not in type_contenu and not type_contenu.startswith("text/"):
            raise PageInaccessible(f"L'adresse {url} n'est pas une page web ({type_contenu}).")
        return texte_de_page(re.sub(r"\x00", "", reponse.text[:TAILLE_MAX]))
