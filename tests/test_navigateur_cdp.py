"""L'adaptateur CDP réel (#64) contre un faux Chromium : un serveur local qui répond comme
`--remote-debugging-port` (`/json/version`, puis le WebSocket du navigateur)."""

import asyncio
import json
from http import HTTPStatus

import pytest
from websockets.asyncio.server import serve

from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.port import AucunePageOuverte, CdpIndisponible, OngletFerme

URL = "https://boards.greenhouse.io/pixelia/jobs/4000001"


PAGE_LUE = {
    "url": URL,
    "titre": "Candidature",
    "visible": True,
    "champs": [
        {
            "balise": "textarea",
            "libelle": "Pourquoi nous ?",
            "nom": "question_1",
            "identifiant": None,
            "autocomplete": None,
            "indication": None,
            "aide": None,
            "limite": 500,
            "obligatoire": True,
            "document": URL,
        }
    ],
}


VISIBILITE = "document.visibilityState"


class FauxChromium:
    """Répond aux commandes de lecture comme un onglet à un seul cadre ; `cibles` est le
    `/json/list` servi (les `webSocketDebuggerUrl` sont complétées)."""

    def __init__(self) -> None:
        self.recus: list[dict] = []
        self.hotes: list[str] = []
        self.reponse: dict = {"result": {"targetId": "ABC"}}
        self.cibles: list[dict] = [{"id": "P1", "type": "page", "url": URL}]
        self.lues: list[str] = []
        """Le chemin WebSocket de chaque cible dont la page a été lue."""

    async def _navigateur(self, connexion) -> None:
        async for brut in connexion:
            message = json.loads(brut)
            self.recus.append(message)
            if message["method"] == "Runtime.evaluate" and message["params"]["expression"] != (
                VISIBILITE
            ):
                self.lues.append(connexion.request.path)
            await connexion.send(json.dumps({"id": message["id"], **self._repondre(message)}))

    def _repondre(self, message: dict) -> dict:
        match message["method"]:
            case "Page.getFrameTree":
                return {"result": {"frameTree": {"frame": {"id": "F1"}}}}
            case "Page.createIsolatedWorld":
                return {"result": {"executionContextId": 7}}
            case "Runtime.evaluate" if (
                message["params"]["expression"] == "document.visibilityState"
            ):
                return {"result": {"result": {"type": "string", "value": "visible"}}}
            case "Runtime.evaluate":
                return {"result": {"result": {"type": "object", "value": PAGE_LUE}}}
        return self.reponse

    def _http(self, connexion, requete):
        if requete.path == "/json/version":
            self.hotes.append(requete.headers["Host"])
            port = connexion.server.sockets[0].getsockname()[1]
            corps = json.dumps(
                {"webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/browser/x"}
            )
            return connexion.respond(HTTPStatus.OK, corps)
        if requete.path == "/json/list":
            port = connexion.server.sockets[0].getsockname()[1]
            corps = json.dumps(
                [
                    {**c, "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/page/{c['id']}"}
                    for c in self.cibles
                ]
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


def test_lire_la_page_n_envoie_que_des_commandes_de_lecture_dans_un_monde_isole():
    async def scenario(faux, cdp):
        return await cdp.lire_page(), faux.recus

    page, recus = asyncio.run(_avec_faux_chromium(scenario))

    assert page.url == URL
    assert [(c.libelle, c.limite, c.obligatoire) for c in page.champs] == [
        ("Pourquoi nous ?", 500, True)
    ]
    assert {m["method"] for m in recus} == {
        "Page.getFrameTree",
        "Page.createIsolatedWorld",
        "Runtime.evaluate",
    }
    evaluations = [m["params"] for m in recus if m["method"] == "Runtime.evaluate"]
    assert all(p["contextId"] == 7 and p.get("userGesture") is not True for p in evaluations)


def test_sans_onglet_web_la_lecture_dit_qu_aucune_page_n_est_ouverte():
    async def scenario(faux, cdp):
        faux.cibles = [
            {"id": "P1", "type": "page", "url": "chrome://newtab/"},
            {"id": "W1", "type": "service_worker", "url": URL},
        ]
        await cdp.lire_page()

    with pytest.raises(AucunePageOuverte):
        asyncio.run(_avec_faux_chromium(scenario))


def test_un_navigateur_injoignable_fait_echouer_la_lecture():
    with pytest.raises(CdpIndisponible):
        asyncio.run(CdpWebSocket("127.0.0.1", 1).lire_page())


def test_lire_un_onglet_donne_lit_celui_la_meme_s_il_n_est_pas_affiche():
    """L'onglet garde son `targetId` quand l'utilisateur y navigue : c'est lui qui est lu."""

    async def scenario(faux, cdp):
        faux.cibles = [
            {"id": "P1", "type": "page", "url": "https://www.example.com/affiche"},
            {"id": "P2", "type": "page", "url": "https://compte.example.com/connexion"},
        ]
        await cdp.lire_page("P2")
        return faux.lues

    assert asyncio.run(_avec_faux_chromium(scenario)) == ["/devtools/page/P2"]


def test_lire_un_onglet_qui_n_existe_plus_le_dit():
    async def scenario(faux, cdp):
        await cdp.lire_page("FERME")

    with pytest.raises(OngletFerme):
        asyncio.run(_avec_faux_chromium(scenario))


def test_fermer_un_onglet_envoie_target_close_target():
    async def scenario(faux, cdp):
        faux.reponse = {"result": {"success": True}}
        await cdp.fermer_onglet("P1")
        return faux.recus

    recus = asyncio.run(_avec_faux_chromium(scenario))

    assert [(m["method"], m["params"]) for m in recus] == [
        ("Target.closeTarget", {"targetId": "P1"})
    ]


def test_fermer_un_onglet_deja_ferme_n_envoie_rien():
    async def scenario(faux, cdp):
        await cdp.fermer_onglet("FERME")
        return faux.recus

    assert asyncio.run(_avec_faux_chromium(scenario)) == []


def test_un_refus_de_fermer_fait_reessayer_l_ordre():
    async def scenario(faux, cdp):
        faux.reponse = {"error": {"code": -32000, "message": "Failed to close target"}}
        await cdp.fermer_onglet("P1")

    with pytest.raises(CdpIndisponible, match="Failed to close target"):
        asyncio.run(_avec_faux_chromium(scenario))


def test_l_onglet_donne_sur_une_page_qui_n_est_pas_web_n_est_pas_dit_ferme():
    """Ouvert mais sur `about:blank` ou une page d'erreur : rien à lire, et surtout pas un autre
    onglet à sa place."""

    async def scenario(faux, cdp):
        faux.cibles = [
            {"id": "P1", "type": "page", "url": URL},
            {"id": "P2", "type": "page", "url": "chrome-error://chromewebdata/"},
        ]
        await cdp.lire_page("P2")

    with pytest.raises(AucunePageOuverte):
        asyncio.run(_avec_faux_chromium(scenario))


def test_activer_un_onglet_ouvert_envoie_target_activate_target():
    async def scenario(faux, cdp):
        faux.reponse = {"result": {}}
        return await cdp.activer_onglet("P1"), faux.recus

    active, recus = asyncio.run(_avec_faux_chromium(scenario))

    assert active is True
    assert [(m["method"], m["params"]) for m in recus] == [
        ("Target.activateTarget", {"targetId": "P1"})
    ]


def test_activer_un_onglet_ferme_n_envoie_rien_et_le_dit():
    async def scenario(faux, cdp):
        return await cdp.activer_onglet("FERME"), faux.recus

    assert asyncio.run(_avec_faux_chromium(scenario)) == (False, [])
