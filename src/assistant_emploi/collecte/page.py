"""Récupération d'une page web et réduction de son HTML : texte lisible et données structurées.

La page d'une Offre peut porter un bloc JSON-LD `JobPosting` (schema.org) : ses champs sont
exacts, ils valent mieux que ce que le modèle devine du texte. La récupération est bornée (délai,
taille, redirections) et refuse les adresses non publiques : le service web est joignable des
autres conteneurs (Dépôt, base) et une URL saisie ne doit pas pouvoir les atteindre.
"""

import asyncio
import ipaddress
import json
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from assistant_emploi.collecte.ats.texte import extraire_ville
from assistant_emploi.collecte.extraction import OffreExtraite

_IGNORES = {"script", "style", "noscript", "svg", "template", "head"}
_BLOCS = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section",
    "article", "header", "footer", "nav", "main", "table", "dt", "dd", "pre", "blockquote",
}  # fmt: skip
_BRUIT = {"nav", "footer", "aside", "button", "select", "dialog"}


_VIDES = {"meta", "link", "br", "img", "hr", "input", "source", "wbr"}


class _LecteurHtml(HTMLParser):
    """Texte lisible d'une page, blocs JSON-LD et microdata `JobPosting` rencontrés."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._morceaux: list[str] = []
        self._ignore = 0
        self._titre = False
        self._json_ld = False
        self.titre = ""
        self.blocs_json_ld: list[str] = []
        self.microdata: dict[tuple[str | None, str], str] = {}
        """Valeurs `itemprop` de la microdata `JobPosting`, par (propriété parente, propriété)."""
        self._micro: list[dict[str, Any]] = []
        self._micro_trouvee = False

    def _micro_debut(self, tag: str, attrs: dict[str, str | None]) -> None:
        propriete = attrs.get("itemprop")
        type_item = attrs.get("itemtype") or ""
        racine = not self._micro and not self._micro_trouvee and "JobPosting" in type_item
        if not self._micro and not racine:
            return
        if tag in _VIDES:
            if propriete and attrs.get("content"):
                self._micro_valeur(propriete, attrs["content"] or "")
            return
        self._micro.append(
            {
                "tag": tag,
                "propriete": propriete,
                "portee": "itemscope" in attrs,
                "morceaux": [],
                "racine": racine,
            }
        )
        if racine:
            self._micro_trouvee = True

    def _micro_valeur(self, propriete: str, valeur: str) -> None:
        parents = [e["propriete"] for e in self._micro if e["portee"] and e["propriete"]]
        parent = parents[-1] if parents else None
        self.microdata.setdefault((parent, propriete), valeur)

    def _micro_fin(self, tag: str) -> None:
        for i in range(len(self._micro) - 1, -1, -1):
            if self._micro[i]["tag"] == tag:
                break
        else:
            return
        while len(self._micro) > i:
            element = self._micro[-1]
            self._micro.pop()
            if element["propriete"]:
                lignes = (
                    " ".join(ligne.split()) for ligne in "".join(element["morceaux"]).splitlines()
                )
                texte = "\n".join(ligne for ligne in lignes if ligne)
                if texte:
                    self._micro_valeur(element["propriete"], texte)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._micro_debut(tag, dict(attrs))
        if self._micro and tag in _BLOCS:
            for element in self._micro:
                element["morceaux"].append("\n")
        if tag == "title":
            self._titre = True
        if tag == "body":
            self._ignore = 0  # un <head> jamais fermé ne doit pas masquer toute la page
        if tag == "script" and "ld+json" in (dict(attrs).get("type") or "").lower():
            self._json_ld = True
            self.blocs_json_ld.append("")
        if tag in _IGNORES | _BRUIT:
            self._ignore += 1
        if tag in _BLOCS:
            self._morceaux.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._micro and tag in _BLOCS:
            for element in self._micro:
                element["morceaux"].append("\n")
        self._micro_fin(tag)
        if tag == "title":
            self._titre = False
        if tag == "script":
            self._json_ld = False
        if tag in _IGNORES | _BRUIT and self._ignore:
            self._ignore -= 1
        if tag in _BLOCS:
            self._morceaux.append("\n")

    def handle_data(self, data: str) -> None:
        for element in self._micro:
            element["morceaux"].append(data)
        if self._json_ld:
            self.blocs_json_ld[-1] += data
        elif self._titre:
            self.titre += data
        elif not self._ignore:
            self._morceaux.append(data)

    def texte(self) -> str:
        lignes = (" ".join(ligne.split()) for ligne in "".join(self._morceaux).splitlines())
        return "\n".join(ligne for ligne in lignes if ligne)


def _lire(html: str) -> _LecteurHtml:
    lecteur = _LecteurHtml()
    lecteur.feed(html)
    lecteur.close()
    return lecteur


def _texte(lecteur: _LecteurHtml) -> str:
    corps = lecteur.texte()
    titre = " ".join(lecteur.titre.split())
    return f"{titre}\n{corps}" if titre and titre not in corps else corps


def texte_de_page(html: str) -> str:
    """Le texte lisible d'une page : sans scripts, styles, navigation ni pied de page, un bloc
    par ligne, le titre de la page en tête (il donne souvent l'intitulé et l'entreprise)."""
    return _texte(_lire(html))


_CONTRATS_JSON_LD = {
    "contractor": "freelance",
    "temporary": "cdd",
    "intern": "stage",
    "cdi": "cdi",
    "cdd": "cdd",
}
"""`employmentType` de schema.org ; `FULL_TIME` ne dit pas si le contrat est un CDI."""


def _noeuds(donnees: Any) -> list[dict[str, Any]]:
    if isinstance(donnees, list):
        return [n for element in donnees for n in _noeuds(element)]
    if isinstance(donnees, dict):
        return [donnees, *_noeuds(donnees.get("@graph", []))]
    return []


def _est_job_posting(noeud: dict[str, Any]) -> bool:
    types = noeud.get("@type")
    return "JobPosting" in (types if isinstance(types, list) else [types])


def _premier(valeur: Any) -> Any:
    return valeur[0] if isinstance(valeur, list) and valeur else valeur


def _offre_json_ld(blocs: list[str]) -> OffreExtraite | None:
    for bloc in blocs:
        try:
            donnees = json.loads(bloc)
        except ValueError:
            continue
        for noeud in _noeuds(donnees):
            if _est_job_posting(noeud):
                return _offre_du_noeud(noeud)
    return None


def _texte_de_description(description: Any) -> str | None:
    if not isinstance(description, str):
        return None
    if "<" not in description:
        description = unescape(description)  # certains sites y mettent du HTML échappé
    return _texte(_lire(description)) or None


def _offre_du_noeud(noeud: dict[str, Any]) -> OffreExtraite:
    employeur = _premier(noeud.get("hiringOrganization"))
    adresse = (_premier(noeud.get("jobLocation")) or {}).get("address") or {}
    description = noeud.get("description")
    contrat = _premier(noeud.get("employmentType"))
    teletravail = noeud.get("jobLocationType")
    ville = adresse.get("addressLocality") if isinstance(adresse, dict) else None
    return OffreExtraite(
        entreprise=(employeur.get("name") if isinstance(employeur, dict) else employeur) or None,
        titre=noeud.get("title") or None,
        ville=extraire_ville(ville) if isinstance(ville, str) else None,
        contrat=_CONTRATS_JSON_LD.get(str(contrat).lower()) if contrat else None,
        teletravail="full_remote" if str(teletravail).upper() == "TELECOMMUTE" else None,
        texte=_texte_de_description(description),
    )


def _offre_microdata(valeurs: dict[tuple[str | None, str], str]) -> OffreExtraite | None:
    """Les champs de la microdata `JobPosting` (France Travail la balise ainsi, sans JSON-LD)."""
    if not valeurs:
        return None
    ville = next((v for (_, p), v in valeurs.items() if p == "addressLocality"), None)
    contrat = valeurs.get((None, "employmentType"), "")
    return OffreExtraite(
        entreprise=valeurs.get(("hiringOrganization", "name")),
        titre=valeurs.get((None, "title")) or valeurs.get((None, "name")),
        ville=extraire_ville(ville) if ville else None,
        contrat=_CONTRATS_JSON_LD.get(contrat.lower()),
        teletravail="full_remote"
        if "TELECOMMUTE" in valeurs.get((None, "jobLocationType"), "").upper()
        else None,
        texte=valeurs.get((None, "description")),
    )


@dataclass(frozen=True)
class Page:
    texte: str
    offre: OffreExtraite | None = None
    """Les champs du bloc JSON-LD `JobPosting` de la page, quand elle en porte un."""


class PageInaccessible(Exception):
    """La page de l'URL n'a pas pu être lue ; le message dit pourquoi, pour l'utilisateur."""


class Pages(Protocol):
    """Port : la page d'une URL."""

    async def recuperer(self, url: str) -> Page: ...


DELAI_PAR_DEFAUT = 10.0
TAILLE_MAX = 2_000_000
"""Octets lus d'une page ; le reste est ignoré."""
REDIRECTIONS_MAX = 5

Resolveur = Callable[[str], Awaitable[list[str]]]


async def resoudre_hote(hote: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(hote, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _est_publique(adresse: str) -> bool:
    ip = ipaddress.ip_address(adresse.split("%")[0])
    return ip.is_global and not ip.is_multicast


class PagesHttpx:
    """Adaptateur réel du port `Pages` : `httpx`, délai, taille et redirections bornés.

    Chaque hôte, y compris celui d'une redirection, est résolu puis refusé s'il pointe vers une
    adresse non publique (loopback, lien local, réseau privé). Garde simple : elle ne couvre pas
    un DNS qui répond autre chose entre la vérification et la connexion.
    """

    def __init__(
        self, client: httpx.AsyncClient | None = None, *, resoudre: Resolveur = resoudre_hote
    ) -> None:
        self._client = client or httpx.AsyncClient(
            timeout=DELAI_PAR_DEFAUT,
            headers={"User-Agent": "assistant-emploi", "Accept": "text/html"},
        )
        self._resoudre = resoudre

    async def aclose(self) -> None:
        await self._client.aclose()

    async def recuperer(self, url: str) -> Page:
        for _ in range(REDIRECTIONS_MAX + 1):
            hote = await self._verifier(url)
            try:
                async with self._client.stream("GET", url, follow_redirects=False) as reponse:
                    if reponse.is_redirect and (suite := reponse.headers.get("location")):
                        url = urljoin(url, suite)
                        continue
                    return await self._lire(reponse, url, hote)
            except httpx.TimeoutException as erreur:
                raise PageInaccessible(
                    f"Le délai est dépassé en lisant la page de {hote}."
                ) from erreur
            except httpx.HTTPError as erreur:
                raise PageInaccessible(
                    f"La page de {hote} est injoignable ({type(erreur).__name__})."
                ) from erreur
        raise PageInaccessible(f"Trop de redirections (plus de {REDIRECTIONS_MAX}) depuis {url}.")

    async def _verifier(self, url: str) -> str:
        morceaux = urlsplit(url)
        if morceaux.scheme.lower() not in {"http", "https"} or not morceaux.hostname:
            raise PageInaccessible(f"L'adresse {url} n'est pas une URL http(s).")
        hote = morceaux.hostname
        try:
            adresses = await self._resoudre(hote)
        except OSError as erreur:
            raise PageInaccessible(f"L'hôte {hote} est introuvable.") from erreur
        if not adresses or not all(_est_publique(a) for a in adresses):
            raise PageInaccessible(f"{hote} pointe vers un réseau privé : adresse refusée.")
        return hote

    async def _lire(self, reponse: httpx.Response, url: str, hote: str) -> Page:
        if reponse.status_code >= 400:
            raise PageInaccessible(f"{hote} a répondu {reponse.status_code} pour cette page.")
        type_contenu = reponse.headers.get("content-type", "text/html").lower()
        if "html" not in type_contenu and not type_contenu.startswith("text/"):
            raise PageInaccessible(f"L'adresse {url} n'est pas une page web ({type_contenu}).")
        octets = bytearray()
        async for morceau in reponse.aiter_bytes():
            octets += morceau
            if len(octets) >= TAILLE_MAX:
                break
        html = re.sub(
            r"\x00", "", bytes(octets[:TAILLE_MAX]).decode(reponse.encoding or "utf-8", "replace")
        )
        lecteur = _lire(html)
        offre = _offre_json_ld(lecteur.blocs_json_ld) or _offre_microdata(lecteur.microdata)
        return Page(texte=_texte(lecteur), offre=offre)
