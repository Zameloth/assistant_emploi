"""L'adaptateur CDP réel (#64) contre un faux Chromium : un serveur local qui répond comme
`--remote-debugging-port` (`/json/version`, puis le WebSocket du navigateur)."""

import asyncio
import json
from http import HTTPStatus

import pytest
from websockets.asyncio.server import serve

from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.port import CdpIndisponible

URL = "https://boards.greenhouse.io/pixelia/jobs/4000001"


class FauxChromium:
    def __init__(self) -> None:
        self.recus: list[dict] = []
        self.hotes: list[str] = []
        self.reponse: dict = {"result": {"targetId": "ABC"}}

    async def _navigateur(self, connexion) -> None:
        async for brut in connexion:
            message = json.loads(brut)
            self.recus.append(message)
            await connexion.send(json.dumps({"id": message["id"], **self.reponse}))

    def _http(self, connexion, requete):
        if requete.path == "/json/version":
            self.hotes.append(requete.headers["Host"])
            port = connexion.server.sockets[0].getsockname()[1]
            corps = json.dumps(
                {"webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/browser/x"}
            )
            return connexion.respond(HTTPStatus.OK, corps)
        return None


async def _avec_faux_chromium(scenario):
    faux = FauxChromium()
    async with serve(faux._navigateur, "127.0.0.1", 0, process_request=faux._http) as serveur:
        port = serveur.sockets[0].getsockname()[1]
        return await scenario(faux, CdpWebSocket("127.0.0.1", port))


def test_creer_onglet_envoie_target_create_target_et_rend_l_identifiant():
    async def scenario(faux, cdp):
        return await cdp.creer_onglet(URL), faux.recus

    cible, recus = asyncio.run(_avec_faux_chromium(scenario))

    assert cible == "ABC"
    assert [(m["method"], m["params"]) for m in recus] == [("Target.createTarget", {"url": URL})]


def test_une_erreur_du_navigateur_fait_echouer_l_ordre():
    async def scenario(faux, cdp):
        faux.reponse = {"error": {"code": -32000, "message": "Invalid URL"}}
        await cdp.creer_onglet(URL)

    with pytest.raises(CdpIndisponible, match="Invalid URL"):
        asyncio.run(_avec_faux_chromium(scenario))


def test_un_navigateur_injoignable_fait_echouer_l_ordre():
    with pytest.raises(CdpIndisponible):
        asyncio.run(CdpWebSocket("127.0.0.1", 1).creer_onglet(URL))


def test_joignable_dit_si_le_navigateur_repond():
    async def scenario(faux, cdp):
        return await cdp.joignable()

    assert asyncio.run(_avec_faux_chromium(scenario)) is True
    assert asyncio.run(CdpWebSocket("127.0.0.1", 1).joignable()) is False
