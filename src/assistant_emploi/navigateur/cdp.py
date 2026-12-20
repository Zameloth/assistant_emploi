"""Adaptateur réel du port `Cdp` : le Chrome DevTools Protocol de Chromium (neko).

`pilote` partage le réseau de neko (`network_mode: service:neko`) : le CDP n'est joint que sur
`127.0.0.1:9222`, jamais publié.
"""

import asyncio
import itertools
import json
import logging
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from assistant_emploi.navigateur.port import (
    AucunePageOuverte,
    CdpIndisponible,
    ChampLu,
    OngletFerme,
    PageLue,
)

logger = logging.getLogger(__name__)

SCRIPT_DE_LECTURE = (Path(__file__).parent / "lecture_dom.js").read_text()
MONDE_DE_LECTURE = "assistant-emploi-lecture"
"""Le monde isolé où s'évalue la lecture : les scripts de la page n'y voient rien et ne peuvent
pas fausser les fonctions du DOM qu'elle appelle."""
COMMANDES_DE_LECTURE = frozenset(
    {"Page.getFrameTree", "Page.createIsolatedWorld", "Runtime.evaluate"}
)
"""Les seules commandes que « Lire cette page » envoie à un onglet : ni `Input.*`, ni
`Page.navigate`, ni `DOM.focus`, rien qui agisse sur la page."""
COMMANDES_DU_NAVIGATEUR = frozenset(
    {"Target.createTarget", "Target.activateTarget", "Target.closeTarget"}
)
"""Les seules commandes envoyées au WebSocket du navigateur : ouvrir l'onglet d'une Candidature,
le remettre devant, et fermer celui que le `pilote` a ouvert (#118)."""


class _RefusDuNavigateur(Exception):
    """Le navigateur a répondu par une erreur à une commande."""


class _SessionDeLecture:
    """Le WebSocket d'une cible (onglet ou iframe), restreint aux `COMMANDES_DE_LECTURE`."""

    _ids = itertools.count(1)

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
        if methode not in COMMANDES_DE_LECTURE:
            raise ValueError(f"commande hors de la lecture : {methode}")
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
        """Évalue `expression` dans un monde isolé du cadre `cadre` ; lève `_RefusDuNavigateur`
        pour un cadre d'un autre processus ou détaché."""
        monde = await self.commande(
            "Page.createIsolatedWorld", {"frameId": cadre, "worldName": MONDE_DE_LECTURE}
        )
        resultat = await self.commande(
            "Runtime.evaluate",
            {
                "expression": expression,
                "contextId": monde["executionContextId"],
                "returnByValue": True,
                "silent": True,
            },
        )
        if "exceptionDetails" in resultat:
            raise _RefusDuNavigateur(resultat["exceptionDetails"].get("text", "exception"))
        return resultat["result"].get("value")

    async def cadres(self) -> list[str]:
        """Les identifiants des cadres de la cible, le principal d'abord."""
        arbre = await self.commande("Page.getFrameTree")
        resultat: list[str] = []
        a_voir = [arbre["frameTree"]]
        while a_voir:
            noeud = a_voir.pop(0)
            resultat.append(noeud["frame"]["id"])
            a_voir.extend(noeud.get("childFrames") or [])
        return resultat


def _page_web(cible: dict) -> bool:
    return cible.get("type") == "page" and urlsplit(cible.get("url", "")).scheme in (
        "http",
        "https",
    )


class CdpWebSocket:
    def __init__(self, hote: str, port: int, delai: float = 10.0) -> None:
        self._hote = hote
        self._port = port
        self._delai = delai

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
        try:
            cibles = await self._cibles()
            pages = [c for c in cibles if _page_web(c)]
            if onglet is not None:
                cible = next(
                    (c for c in cibles if c.get("id") == onglet and c.get("type") == "page"), None
                )
                if cible is None:
                    raise OngletFerme(f"l'onglet {onglet} est fermé")
                if not _page_web(cible):
                    raise AucunePageOuverte(f"l'onglet {onglet} n'affiche pas une page web")
            elif not pages:
                raise AucunePageOuverte("aucun onglet n'affiche une page web")
            else:
                cible = await self._onglet_actif(pages)
            lus, cadres_lus = await self._lire_cible(
                cible["webSocketDebuggerUrl"], set(), principal_requis=True
            )
            principal = lus[0]
            rattachees = {cible["id"]}
            for cible in cibles:  # `/json/list` donne un parent avant ses iframes
                if cible.get("type") == "iframe" and cible.get("parentId") in rattachees:
                    rattachees.add(cible["id"])
                    autres, cadres_lus = await self._lire_cible(
                        cible["webSocketDebuggerUrl"], cadres_lus
                    )
                    lus.extend(autres)
        except (
            httpx.HTTPError,
            WebSocketException,
            OSError,
            TimeoutError,
            KeyError,
            ValueError,
        ) as erreur:
            raise CdpIndisponible(f"lecture de la page impossible : {erreur!r}") from erreur
        return PageLue(
            url=principal["url"],
            titre=principal["titre"],
            champs=[ChampLu.model_validate(champ) for lu in lus for champ in lu["champs"]],
        )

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
        self, url_ws: str, deja_lus: set[str], *, principal_requis: bool = False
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
                    lu = await session.evaluer(SCRIPT_DE_LECTURE, cadre=cadre)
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
