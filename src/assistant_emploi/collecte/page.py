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
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from html import unescape
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from assistant_emploi.collecte.ats.texte import extraire_ville, normaliser_contrat
from assistant_emploi.collecte.extraction import IndicesPage, OffreExtraite
from assistant_emploi.collecte.url import url_sans_identifiant_de_compte

_IGNORES = {"script", "style", "noscript", "svg", "template", "head"}
_BLOCS = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section",
    "article", "header", "footer", "nav", "main", "table", "dt", "dd", "pre", "blockquote",
}  # fmt: skip
_BRUIT = {"nav", "footer", "aside", "button", "select", "dialog"}
_VIDES = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "wbr",
}


class _LecteurHtml(HTMLParser):
    """Texte lisible d'une page, blocs JSON-LD rencontrés."""

    def __init__(self, classes_blocs: tuple[str, ...] = ()) -> None:
        super().__init__(convert_charrefs=True)
        self._classes_blocs = classes_blocs
        self._morceaux: list[str] = []
        self._ignore = 0
        self._titre = False
        self._json_ld = False
        self.titre = ""
        self.blocs_json_ld: list[str] = []
        self.description = ""
        self.og_title = ""
        self._h1 = 0
        self._dans_h1 = False
        self._debut_h1 = 0
        self.texte_h1 = ""
        self._bloc: tuple[str, int, int] | None = (
            None  # (classe, début dans `_morceaux`, profondeur)
        )
        self.blocs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._titre = True
        if self._bloc is not None and tag not in _VIDES:
            self._bloc = (self._bloc[0], self._bloc[1], self._bloc[2] + 1)
        elif self._bloc is None and not self._ignore and self._classes_blocs:
            classes = (dict(attrs).get("class") or "").split()
            classe = next((c for c in self._classes_blocs if c in classes), None)
            if classe is not None and classe not in self.blocs:
                self._bloc = (classe, len(self._morceaux), 1)
        if tag == "meta":
            meta = dict(attrs)
            if (meta.get("name") or "").lower() == "description":
                self.description = meta.get("content") or ""
            if (meta.get("property") or "").lower() == "og:title":
                self.og_title = meta.get("content") or ""
        if tag == "h1" and not self._ignore:
            self._h1 += 1
            self._dans_h1 = True
            if self._h1 == 1:
                self._debut_h1 = len(self._morceaux)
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
        if tag == "title":
            self._titre = False
        if self._bloc is not None and tag not in _VIDES:
            classe, debut, profondeur = self._bloc
            if profondeur > 1:
                self._bloc = (classe, debut, profondeur - 1)
            else:
                if texte := self._texte_depuis(debut):
                    self.blocs[classe] = texte
                self._bloc = None
        if tag == "h1":
            self._dans_h1 = False
        if tag == "script":
            self._json_ld = False
        if tag in _IGNORES | _BRUIT and self._ignore:
            self._ignore -= 1
        if tag in _BLOCS:
            self._morceaux.append("\n")

    def handle_data(self, data: str) -> None:
        if self._json_ld:
            self.blocs_json_ld[-1] += data
        elif self._titre:
            self.titre += data
        elif not self._ignore:
            self._morceaux.append(data)
            if self._dans_h1 and self._h1 == 1:
                self.texte_h1 += data

    @property
    def ancre(self) -> bool:
        """Exactement un `<h1>` : le texte de l'Offre commence là, après les cartes d'autres
        Offres (résultats, similaires) que les portails mettent avant."""
        return self._h1 == 1

    @staticmethod
    def _lignes(morceaux: list[str]) -> str:
        lignes = (" ".join(ligne.split()) for ligne in "".join(morceaux).splitlines())
        return "\n".join(ligne for ligne in lignes if ligne)

    def _texte_depuis(self, debut: int) -> str:
        return self._lignes(self._morceaux[debut:])

    def texte_du_bloc(self) -> str:
        """Tout le texte lu : le HTML donné est celui d'un seul bloc, pas d'une page."""
        return self._texte_depuis(0)

    def texte(self) -> str:
        return self._lignes(self._morceaux[self._debut_h1 :] if self.ancre else self._morceaux)


def _lire(html: str, classes_blocs: tuple[str, ...] = ()) -> _LecteurHtml:
    lecteur = _LecteurHtml(classes_blocs)
    lecteur.feed(html)
    lecteur.close()
    return lecteur


def _texte(lecteur: _LecteurHtml) -> str:
    corps = lecteur.texte()
    titre = " ".join(lecteur.titre.split())
    if lecteur.ancre:  # le titre de la page est un indice à part (`IndicesPage`)
        return corps
    return f"{titre}\n{corps}" if titre and titre not in corps else corps


def texte_de_page(html: str) -> str:
    """Le texte lisible d'une page : sans scripts, styles, navigation ni pied de page, un bloc
    par ligne, le titre de la page en tête (il donne souvent l'intitulé et l'entreprise)."""
    return _texte(_lire(html))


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


def _offre_json_ld(blocs: Sequence[str]) -> OffreExtraite | None:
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


def _texte_du_noeud(noeud: dict[str, Any]) -> str | None:
    """La description, puis le profil demandé (`qualifications`) quand le site le range à part,
    comme Welcome to the Jungle ; un profil déjà dans la description n'est pas répété."""
    description = _texte_de_description(noeud.get("description"))
    profil = _texte_de_description(noeud.get("qualifications"))
    if description is None or profil is None or profil in description:
        return description
    return f"{description}\n{profil}"


def _offre_du_noeud(noeud: dict[str, Any]) -> OffreExtraite:
    employeur = _premier(noeud.get("hiringOrganization"))
    lieu = _premier(noeud.get("jobLocation"))
    adresse = lieu.get("address") if isinstance(lieu, dict) else None
    types = noeud.get("employmentType")
    # Même vocabulaire que les ATS ; `FULL_TIME` ne dit pas si le contrat est un CDI.
    contrat = next(
        (
            c
            for t in (types if isinstance(types, list) else [types])
            if isinstance(t, str) and (c := normaliser_contrat(t))
        ),
        None,
    )
    ville = adresse.get("addressLocality") if isinstance(adresse, dict) else None
    return OffreExtraite(
        entreprise=(employeur.get("name") if isinstance(employeur, dict) else employeur) or None,
        titre=noeud.get("title") or None,
        ville=extraire_ville(ville) if isinstance(ville, str) else None,
        contrat=contrat,
        # `jobLocationType: TELECOMMUTE` n'est pas lu : il couvre aussi le télétravail partiel.
        texte=_texte_du_noeud(noeud),
    )


@dataclass(frozen=True)
class Page:
    texte: str
    offre: OffreExtraite | None = None
    """Les champs du bloc JSON-LD `JobPosting` de la page, quand elle en porte un."""
    indices: IndicesPage = IndicesPage()
    """Titre, `<h1>` et méta de la page : ils désignent l'Offre visée."""
    blocs: dict[str, str] = field(default_factory=dict)
    """Le texte du premier bloc non vide de chacune des classes CSS demandées (`classes_blocs`),
    sans le reste de la page ; une classe absente de la page, ou au bloc vide, n'a pas d'entrée."""
    url_finale: str | None = None
    """L'adresse de la page lue, après les redirections suivies (vide pour une page lue d'un
    HTML déjà en main). Une redirection vers une page de connexion s'y reconnaît."""


def _propre(texte: str) -> str | None:
    return " ".join(texte.split()) or None


def lire_page(html: str, *, classes_blocs: tuple[str, ...] = ()) -> Page:
    """Le texte, les champs JSON-LD et les indices d'une page HTML, et le texte des blocs des
    `classes_blocs` demandées (la description d'une Offre que le portail isole dans un bloc)."""
    lecteur = _lire(html, classes_blocs)
    return Page(
        texte=_texte(lecteur),
        offre=_offre_json_ld(lecteur.blocs_json_ld),
        blocs=lecteur.blocs,
        indices=IndicesPage(
            titre_page=_propre(lecteur.titre),
            h1=_propre(lecteur.texte_h1) if lecteur.ancre else None,
            description=_propre(lecteur.description),
            og_title=_propre(lecteur.og_title),
        ),
    )


def lire_extrait_de_page(json_ld: Sequence[str], description: str | None) -> OffreExtraite:
    """L'Offre d'une page dont l'extension n'a prélevé que les blocs JSON-LD et le HTML du bloc de
    description (#128), par les règles de `lire_page` : la description du `JobPosting`, sinon le
    texte du bloc. `texte` est vide si la page n'a ni l'une ni l'autre."""
    offre = _offre_json_ld(json_ld) or OffreExtraite()
    # Les Offres de partenaires de France Travail ont des `\n` écrits en toutes lettres.
    bloc = (description or "").replace("\\n", "\n")
    texte = offre.texte or _lire(bloc).texte_du_bloc()
    # Un NUL échappé dans le JSON-LD serait refusé par Postgres.
    return offre.model_copy(update={"texte": texte.replace("\x00", "").strip() or None})


class PageInaccessible(Exception):
    """La page de l'URL n'a pas pu être lue ; le message dit pourquoi, pour l'utilisateur."""

    def __init__(self, message: str, *, statut: int | None = None, hote: str | None = None) -> None:
        super().__init__(message)
        self.hote = hote
        """L'hôte qui a répondu, après les redirections suivies."""
        self.statut = statut
        """Le code HTTP de la réponse, quand il y en a une (absent : panne réseau, délai)."""


class Pages(Protocol):
    """Port : la page d'une URL."""

    async def recuperer(self, url: str) -> Page: ...


USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:162.0) Gecko/20100101 Firefox/162.0"
"""Le User-Agent des lectures qui se présentent en navigateur (LinkedIn, liens de suivi) :
générique, ni le nom du projet ni une adresse email. À tenir à jour : un site peut refuser une
version trop ancienne (le relais des alertes sur l'hôte des Offres refusait Firefox 128)."""
DELAI_PAR_DEFAUT = 10.0
TAILLE_MAX = 2_000_000
"""Octets lus d'une page ; le reste est ignoré."""
REDIRECTIONS_MAX = 5

Resolveur = Callable[[str], Awaitable[list[str]]]


async def resoudre_hote(hote: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(hote, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def resoudre_hote_bloquant(hote: str) -> list[str]:
    """`resoudre_hote`, pour un appelant synchrone (la lecture des alertes, dans un fil)."""
    infos = socket.getaddrinfo(hote, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def est_publique(adresse: str) -> bool:
    """Vrai pour une adresse IP joignable d'Internet : ni loopback, ni lien local, ni privée."""
    ip = ipaddress.ip_address(adresse.split("%")[0])
    return ip.is_global and not ip.is_multicast


class PagesHttpx:
    """Adaptateur réel du port `Pages` : `httpx`, délai, taille et redirections bornés.

    Chaque hôte, y compris celui d'une redirection, est résolu puis refusé s'il pointe vers une
    adresse non publique (loopback, lien local, réseau privé). Garde simple : elle ne couvre pas
    un DNS qui répond autre chose entre la vérification et la connexion.
    """

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        resoudre: Resolveur = resoudre_hote,
        classes_blocs: tuple[str, ...] = (),
    ) -> None:
        self._classes_blocs = classes_blocs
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
                        url = url_sans_identifiant_de_compte(urljoin(url, suite))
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
        if not adresses or not all(est_publique(a) for a in adresses):
            raise PageInaccessible(f"{hote} pointe vers un réseau privé : adresse refusée.")
        return hote

    async def _lire(self, reponse: httpx.Response, url: str, hote: str) -> Page:
        if reponse.status_code >= 400:
            raise PageInaccessible(
                f"{hote} a répondu {reponse.status_code} pour cette page.",
                statut=reponse.status_code,
                hote=hote,
            )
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
        return replace(lire_page(html, classes_blocs=self._classes_blocs), url_finale=url)
