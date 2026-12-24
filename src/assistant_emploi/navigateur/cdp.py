"""Adaptateur réel du port `Cdp` : le Chrome DevTools Protocol de Chromium (neko).

`pilote` partage le réseau de neko (`network_mode: service:neko`) : le CDP n'est joint que sur
`127.0.0.1:9222`, jamais publié.
"""

import asyncio
import itertools
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from assistant_emploi.navigateur.port import (
    AucunePageOuverte,
    CadreEnregistre,
    CdpIndisponible,
    ChampLu,
    OngletFerme,
    PageLue,
)
from assistant_emploi.navigateur.pre_remplissage import (
    MESSAGE_ATS_INCONNU,
    Adaptateur,
    AtsInconnu,
    ChampDuFormulaire,
    ChampPreRempli,
    PreRemplissage,
    ValeursDuDossier,
    bilan,
    reconnaitre_ats,
)

logger = logging.getLogger(__name__)

_ICI = Path(__file__).parent


def _script(nom: str) -> str:
    """Un script du DOM, précédé de `dom_commun.js`, dans une seule fonction appelée aussitôt."""
    commun = (_ICI / "dom_commun.js").read_text()
    return f"(() => {{\n{commun}\n{(_ICI / nom).read_text()}\n}})()"


SCRIPT_DE_LECTURE = _script("lecture_dom.js")
SCRIPT_DE_REMPLISSAGE = _script("remplissage_dom.js")
SCRIPT_D_INSTANTANE = """(() => ({
  url: location.href,
  html: (document.doctype ? new XMLSerializer().serializeToString(document.doctype) + "\\n" : "")
    + document.documentElement.outerHTML,
}))()"""
"""Le DOM du cadre tel qu'il est (valeurs saisies non comprises), sans rien y toucher."""
MONDE_DE_LECTURE = "assistant-emploi-lecture"
"""Le monde isolé où s'évalue la lecture : les scripts de la page n'y voient rien et ne peuvent
pas fausser les fonctions du DOM qu'elle appelle."""
COMMANDES_DE_LECTURE = frozenset(
    {"Page.getFrameTree", "Page.createIsolatedWorld", "Runtime.evaluate"}
)
"""Les seules commandes que « Lire cette page » envoie à un onglet : ni `Input.*`, ni
`Page.navigate`, ni `DOM.focus`, rien qui agisse sur la page."""
COMMANDES_DE_REMPLISSAGE = COMMANDES_DE_LECTURE | {"DOM.setFileInputFiles"}
"""« Pré-remplir » (#95) y ajoute seulement de joindre un fichier : la saisie passe par le DOM
(`remplissage_dom.js`), jamais par `Input.*` ; ni `Page.navigate`, ni clic."""
COMMANDES_DU_NAVIGATEUR = frozenset(
    {"Target.createTarget", "Target.activateTarget", "Target.closeTarget"}
)
"""Les seules commandes envoyées au WebSocket du navigateur : ouvrir l'onglet d'une Candidature,
le remettre devant, et fermer celui que le `pilote` a ouvert (#118)."""


_PANNES_CDP = (httpx.HTTPError, WebSocketException, OSError, TimeoutError, KeyError, ValueError)
"""Ce qu'un CDP injoignable, qui se ferme ou répond de travers fait lever (`CdpIndisponible`)."""


class _RefusDuNavigateur(Exception):
    """Le navigateur a répondu par une erreur à une commande."""


class _SessionDeLecture:
    """Le WebSocket d'une cible (onglet ou iframe), restreint aux `COMMANDES_DE_LECTURE`."""

    _ids = itertools.count(1)
    _commandes = COMMANDES_DE_LECTURE

    def __init__(self, url_ws: str, delai: float) -> None:
        self._url_ws = url_ws
        self._delai = delai
        self._ws: ClientConnection | None = None

    async def __aenter__(self) -> Self:
        self._ws = await connect(self._url_ws, open_timeout=self._delai, max_size=None)
        return self

    async def __aexit__(
        self, *exc: type[BaseException] | BaseException | TracebackType | None
    ) -> None:
        if self._ws is not None:
            await self._ws.close()

    async def commande(self, methode: str, params: dict[str, Any] | None = None) -> dict:
        if methode not in self._commandes:
            raise ValueError(f"commande refusée : {methode}")
        assert self._ws is not None
        identifiant = next(self._ids)
        await self._ws.send(
            json.dumps({"id": identifiant, "method": methode, "params": params or {}})
        )
        async with asyncio.timeout(self._delai):
            while True:
                message = json.loads(await self._ws.recv())
                if message.get("id") != identifiant:
                    continue  # un événement : aucun domaine n'est activé, il n'y en a guère
                if "error" in message:
                    raise _RefusDuNavigateur(message["error"].get("message", ""))
                return message["result"]

    async def evaluer(self, expression: str, *, cadre: str) -> Any:
        """Évalue `expression` dans un nouveau monde isolé du cadre `cadre` ; lève
        `_RefusDuNavigateur` pour un cadre d'un autre processus ou détaché."""
        return await self.evaluer_dans(await self.monde(cadre), expression)

    async def monde(self, cadre: str) -> int:
        """Crée un monde isolé dans le cadre `cadre` ; renvoie son `executionContextId`."""
        monde = await self.commande(
            "Page.createIsolatedWorld", {"frameId": cadre, "worldName": MONDE_DE_LECTURE}
        )
        return monde["executionContextId"]

    async def evaluer_dans(self, monde: int, expression: str, *, par_valeur: bool = True) -> Any:
        """Évalue `expression` dans le monde `monde` : sa valeur, ou sans `par_valeur` la
        référence (`objectId`) de l'objet qu'elle donne."""
        resultat = await self.commande(
            "Runtime.evaluate",
            {
                "expression": expression,
                "contextId": monde,
                "returnByValue": par_valeur,
                "silent": True,
            },
        )
        if "exceptionDetails" in resultat:
            raise _RefusDuNavigateur(resultat["exceptionDetails"].get("text", "exception"))
        return resultat["result"].get("value") if par_valeur else resultat["result"]["objectId"]

    async def cadres(self) -> list[str]:
        """Les identifiants des cadres de la cible, le principal d'abord."""
        return [cadre for cadre, _ in await self.cadres_et_urls()]

    async def cadres_et_urls(self) -> list[tuple[str, str]]:
        """Les cadres de la cible et leur URL, le principal d'abord."""
        arbre = await self.commande("Page.getFrameTree")
        resultat: list[tuple[str, str]] = []
        a_voir = [arbre["frameTree"]]
        while a_voir:
            noeud = a_voir.pop(0)
            resultat.append((noeud["frame"]["id"], noeud["frame"].get("url", "")))
            a_voir.extend(noeud.get("childFrames") or [])
        return resultat


class _SessionDeRemplissage(_SessionDeLecture):
    """Une session de lecture qui peut aussi joindre un fichier à un champ."""

    _commandes = COMMANDES_DE_REMPLISSAGE

    async def joindre(self, monde: int, index: int, chemin: str) -> None:
        """Joint le fichier `chemin` (vu par Chromium) au champ `index` de l'inventaire ; la
        page reçoit `input` et `change`, comme après le sélecteur de fichiers."""
        reference = await self.evaluer_dans(monde, f"__ae.element({index})", par_valeur=False)
        await self.commande("DOM.setFileInputFiles", {"files": [chemin], "objectId": reference})


def _page_web(cible: dict) -> bool:
    return cible.get("type") == "page" and urlsplit(cible.get("url", "")).scheme in (
        "http",
        "https",
    )


def _iframes_de(onglet: dict, cibles: list[dict]) -> list[dict]:
    """Les iframes d'un autre site de l'onglet, isolées dans leur propre processus : des cibles
    `iframe` rattachées par `parentId`, à l'onglet ou à l'une d'elles (`/json/list` donne un
    parent avant ses iframes)."""
    rattachees = {onglet["id"]}
    iframes = []
    for cible in cibles:
        if cible.get("type") == "iframe" and cible.get("parentId") in rattachees:
            rattachees.add(cible["id"])
            iframes.append(cible)
    return iframes


class CdpWebSocket:
    def __init__(
        self,
        hote: str,
        port: int,
        delai: float = 10.0,
        *,
        reconnaitre: Callable[[str], Adaptateur | None] = reconnaitre_ats,
    ) -> None:
        """`reconnaitre` : l'adaptateur de pré-remplissage d'une URL (les tests y servent des
        pages enregistrées depuis `127.0.0.1`)."""
        self._hote = hote
        self._port = port
        self._delai = delai
        self._reconnaitre = reconnaitre

    async def joignable(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=self._delai) as http:
                (
                    await http.get(f"http://{self._hote}:{self._port}/json/version")
                ).raise_for_status()
        except (httpx.HTTPError, OSError):
            return False
        return True

    async def _cibles(self) -> list[dict]:
        """`/json/list` : les cibles, l'onglet le plus récemment actif d'abord."""
        async with httpx.AsyncClient(timeout=self._delai) as http:
            reponse = await http.get(f"http://{self._hote}:{self._port}/json/list")
            reponse.raise_for_status()
        return reponse.json()

    async def lire_page(self, onglet: str | None = None) -> PageLue:
        """Lit l'onglet `onglet`, affiché ou non, quelle que soit la page où il est (son
        `targetId` ne change pas quand on y navigue) ; sans `onglet`, l'onglet actif : le
        premier onglet web visible de `/json/list` (trié par activité récente), sinon le plus
        récent. Chaque cadre est lu dans un monde isolé ; les
        iframes d'un autre site, isolées dans leur propre processus, sont des cibles `iframe`
        rattachées à l'onglet par `parentId`, lues de la même façon."""
        lus = await self._evaluer_l_onglet(onglet, SCRIPT_DE_LECTURE, "lecture de la page")
        principal = lus[0]
        return PageLue(
            url=principal["url"],
            titre=principal["titre"],
            champs=[ChampLu.model_validate(champ) for lu in lus for champ in lu["champs"]],
        )

    async def instantane(self, onglet: str | None = None) -> list[CadreEnregistre]:
        """« Enregistrer cette page » (#95) : le DOM sérialisé de chaque cadre de l'onglet (ou
        de l'onglet actif), le principal d'abord, par les seules commandes de la lecture."""
        lus = await self._evaluer_l_onglet(onglet, SCRIPT_D_INSTANTANE, "instantané de la page")
        return [CadreEnregistre.model_validate(lu) for lu in lus]

    async def _evaluer_l_onglet(self, onglet: str | None, script: str, quoi: str) -> list[dict]:
        """Évalue `script` dans chaque cadre de l'onglet visé et de ses iframes d'un autre site ;
        les résultats, le cadre principal d'abord. Lève `CdpIndisponible`, `OngletFerme` et
        `AucunePageOuverte`."""
        try:
            cibles = await self._cibles()
            cible = await self._onglet_vise(cibles, onglet)
            lus, cadres_lus = await self._lire_cible(
                cible["webSocketDebuggerUrl"], set(), script, principal_requis=True
            )
            for iframe in _iframes_de(cible, cibles):
                autres, cadres_lus = await self._lire_cible(
                    iframe["webSocketDebuggerUrl"], cadres_lus, script
                )
                lus.extend(autres)
        except _PANNES_CDP as erreur:
            raise CdpIndisponible(f"{quoi} impossible : {erreur!r}") from erreur
        return lus

    async def _onglet_vise(self, cibles: list[dict], onglet: str | None) -> dict:
        """L'onglet `onglet`, ou à défaut l'onglet actif ; lève `OngletFerme` et
        `AucunePageOuverte`."""
        if onglet is not None:
            cible = next(
                (c for c in cibles if c.get("id") == onglet and c.get("type") == "page"), None
            )
            if cible is None:
                raise OngletFerme(f"l'onglet {onglet} est fermé")
            if not _page_web(cible):
                raise AucunePageOuverte(f"l'onglet {onglet} n'affiche pas une page web")
            return cible
        pages = [c for c in cibles if _page_web(c)]
        if not pages:
            raise AucunePageOuverte("aucun onglet n'affiche une page web")
        return await self._onglet_actif(pages)

    async def pre_remplir(self, onglet: str | None, valeurs: ValeursDuDossier) -> PreRemplissage:
        """Cherche, dans l'onglet puis dans ses iframes d'un autre site, le premier cadre dont
        l'URL a un adaptateur, et y remplit le formulaire. L'URL de l'onglet est reconnue la
        première : un refus (LinkedIn…) tombe avant tout le reste."""
        try:
            cibles = await self._cibles()
            cible = await self._onglet_vise(cibles, onglet)
            for rattachee in [cible, *_iframes_de(cible, cibles)]:
                async with _SessionDeRemplissage(
                    rattachee["webSocketDebuggerUrl"], self._delai
                ) as session:
                    for cadre, url in await session.cadres_et_urls():
                        adaptateur = self._reconnaitre(url)
                        if adaptateur is not None:
                            champs = await _remplir(session, cadre, adaptateur, valeurs)
                            return PreRemplissage(
                                url=cible["url"], ats=adaptateur.nom, champs=champs
                            )
        except (*_PANNES_CDP, _RefusDuNavigateur) as erreur:
            raise CdpIndisponible(f"pré-remplissage impossible : {erreur!r}") from erreur
        raise AtsInconnu(MESSAGE_ATS_INCONNU)

    async def _onglet_actif(self, pages: list[dict]) -> dict:
        for page in pages:
            try:
                async with _SessionDeLecture(page["webSocketDebuggerUrl"], self._delai) as session:
                    cadre = (await session.cadres())[0]
                    if await session.evaluer("document.visibilityState", cadre=cadre) == "visible":
                        return page
            except _RefusDuNavigateur:
                continue
        return pages[0]

    async def _lire_cible(
        self, url_ws: str, deja_lus: set[str], script: str, *, principal_requis: bool = False
    ) -> tuple[list[dict], set[str]]:
        """Lit chaque cadre de la cible pas encore lu, le principal d'abord ; un cadre
        illisible (d'un autre processus, détaché pendant la lecture) est passé, sauf le
        principal quand il est requis (`CdpIndisponible`)."""
        lus = []
        cadres_lus = set(deja_lus)
        async with _SessionDeLecture(url_ws, self._delai) as session:
            for rang, cadre in enumerate(await session.cadres()):
                if cadre in cadres_lus:
                    continue
                try:
                    lu = await session.evaluer(script, cadre=cadre)
                except _RefusDuNavigateur as erreur:
                    if rang == 0 and principal_requis:
                        raise CdpIndisponible(f"onglet illisible : {erreur}") from erreur
                    logger.info("cadre %s non lu : %s", cadre, erreur)
                    continue
                cadres_lus.add(cadre)
                if isinstance(lu, dict):
                    lus.append(lu)
                elif rang == 0 and principal_requis:
                    raise CdpIndisponible("onglet illisible : lecture sans résultat")
        return lus, cadres_lus

    async def creer_onglet(self, url: str) -> str:
        """`Target.createTarget` sur le WebSocket du navigateur (pas celui d'un onglet : `new_page`
        de Playwright plante sur le contexte par défaut, voir #18)."""
        resultat = await self._commande_du_navigateur("Target.createTarget", {"url": url})
        return resultat["targetId"]

    async def activer_onglet(self, onglet: str) -> bool:
        """`Target.activateTarget`, seulement si `onglet` est encore un onglet (`page`)."""
        if not await self._onglet_ouvert(onglet):
            return False
        await self._commande_du_navigateur("Target.activateTarget", {"targetId": onglet})
        return True

    async def fermer_onglet(self, onglet: str) -> None:
        """`Target.closeTarget`, seulement si `onglet` est encore un onglet (`page`) du
        navigateur : un onglet déjà fermé n'est pas une erreur, et ni le navigateur ni une
        iframe ne sont fermés."""
        if await self._onglet_ouvert(onglet):
            await self._commande_du_navigateur("Target.closeTarget", {"targetId": onglet})

    async def _onglet_ouvert(self, onglet: str) -> bool:
        try:
            cibles = await self._cibles()
        except (httpx.HTTPError, OSError, ValueError) as erreur:
            raise CdpIndisponible(f"CDP injoignable : {erreur!r}") from erreur
        return any(c.get("id") == onglet and c.get("type") == "page" for c in cibles)

    async def _commande_du_navigateur(self, methode: str, params: dict[str, Any]) -> dict:
        """Envoie une des `COMMANDES_DU_NAVIGATEUR` au WebSocket du navigateur ; lève
        `CdpIndisponible` s'il est injoignable ou refuse la commande."""
        if methode not in COMMANDES_DU_NAVIGATEUR:
            raise ValueError(f"commande hors du pilote : {methode}")
        try:
            async with httpx.AsyncClient(timeout=self._delai) as http:
                version = await http.get(f"http://{self._hote}:{self._port}/json/version")
                version.raise_for_status()
            async with connect(
                version.json()["webSocketDebuggerUrl"], open_timeout=self._delai
            ) as ws:
                await ws.send(json.dumps({"id": 1, "method": methode, "params": params}))
                reponse = json.loads(await ws.recv())
        except (httpx.HTTPError, WebSocketException, OSError, KeyError, ValueError) as erreur:
            raise CdpIndisponible(f"CDP injoignable : {erreur!r}") from erreur
        if "error" in reponse:
            raise CdpIndisponible(f"{methode} refusé : {reponse['error']['message']}")
        return reponse["result"]


async def _remplir(
    session: _SessionDeRemplissage,
    cadre: str,
    adaptateur: Adaptateur,
    valeurs: ValeursDuDossier,
) -> list[ChampPreRempli]:
    """Le pré-remplissage d'un cadre, dans l'ordre de l'adaptateur : les fichiers d'abord (le
    CV, dont l'analyse par l'ATS écrase les champs), l'attente, la saisie de l'utilisateur rétablie
    si la page l'a écrasée, puis les textes dans les champs qu'il n'avait pas saisis ; enfin le
    bilan, montré par un contour sur chaque champ."""
    monde = await session.monde(cadre)
    await session.evaluer_dans(monde, SCRIPT_DE_REMPLISSAGE)

    async def inventorier() -> list[ChampDuFormulaire]:
        brut = await session.evaluer_dans(monde, "__ae.inventorier()")
        return [ChampDuFormulaire.model_validate(champ) for champ in brut]

    avant = await inventorier()
    await session.evaluer_dans(monde, "__ae.memoriser()")
    fichiers = adaptateur.fichiers([c for c in avant if not c.rempli], valeurs)
    for fichier in fichiers:
        await session.joindre(monde, fichier.index, fichier.chemin)
    if fichiers:
        await asyncio.sleep(adaptateur.attente_apres_fichiers)
        await session.evaluer_dans(monde, "__ae.restaurer()")
    saisis = {c.cle for c in avant if c.rempli}

    def a_remplir(champ: ChampDuFormulaire) -> bool:
        """Ni saisi par l'utilisateur avant l'ordre, ni tapé par lui depuis ; un champ rempli sans
        clé sûre (ni id ni name) n'est jamais écrasé, faute de savoir qui l'a rempli."""
        return champ.cle not in saisis and not champ.touche and (champ.nomme or not champ.rempli)

    consignes = adaptateur.consignes([c for c in await inventorier() if a_remplir(c)], valeurs)
    for consigne in consignes:
        # `remplir` refuse encore un champ que l'utilisateur vient de taper.
        await session.evaluer_dans(
            monde, f"__ae.remplir({consigne.index}, {json.dumps(consigne.valeur)})"
        )
    apres = await inventorier()
    theo = [*avant, *(c for c in apres if c.touche)]
    etats = bilan(apres, deja_saisis=theo, consignes=consignes, fichiers=fichiers)
    marques = json.dumps([{"index": e.index, "etat": e.etat} for e in etats])
    await session.evaluer_dans(monde, f"__ae.marquer({marques})")
    return etats
