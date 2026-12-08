"""Adaptateur réel du port `Cdp` : le Chrome DevTools Protocol de Chromium (neko).

`pilote` partage le réseau de neko (`network_mode: service:neko`) : le CDP n'est joint que sur
`127.0.0.1:9222`, jamais publié.
"""

import json

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from assistant_emploi.navigateur.port import CdpIndisponible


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

    async def creer_onglet(self, url: str) -> str:
        """`Target.createTarget` sur le WebSocket du navigateur (pas celui d'un onglet : `new_page`
        de Playwright plante sur le contexte par défaut, voir #18)."""
        try:
            async with httpx.AsyncClient(timeout=self._delai) as http:
                version = await http.get(f"http://{self._hote}:{self._port}/json/version")
                version.raise_for_status()
            async with connect(
                version.json()["webSocketDebuggerUrl"], open_timeout=self._delai
            ) as ws:
                await ws.send(
                    json.dumps({"id": 1, "method": "Target.createTarget", "params": {"url": url}})
                )
                reponse = json.loads(await ws.recv())
        except (httpx.HTTPError, WebSocketException, OSError, KeyError, ValueError) as erreur:
            raise CdpIndisponible(f"CDP injoignable : {erreur!r}") from erreur
        if "error" in reponse:
            raise CdpIndisponible(f"Target.createTarget refusé : {reponse['error']['message']}")
        return reponse["result"]["targetId"]
