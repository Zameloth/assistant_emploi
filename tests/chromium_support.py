"""Un vrai Chromium headless pour les tests de lecture du DOM (#65), et un serveur local des
pages de formulaire enregistrées (`tests/fixtures/formulaires`).

Le serveur écoute sur `127.0.0.1` : une page de `127.0.0.1` qui intègre une iframe de
`localhost` donne une iframe d'un autre site, que Chromium isole dans son propre processus (une
cible CDP `iframe`), comme un formulaire d'ATS intégré à un site carrière. `{{PORT}}` est
remplacé par le port du serveur dans les pages servies.

Les mêmes pages sont aussi servies en `https` sous les noms de `HOTES_HTTPS` (`url_https`), que
Chromium résout vers un second serveur local, au certificat jetable : une page y a la vraie adresse
d'un ATS ou de LinkedIn, sans réseau.

Chromium est cherché dans `CHROMIUM` puis dans le PATH (`chromium`, `google-chrome`…) ; sans
lui, les tests sont ignorés, sauf en CI (`CI` défini) où ils échouent.

Les helpers de ce module parlent au CDP directement (navigation, script injecté, lecture du
monde de la page) : ils préparent et observent la page, ils ne sont pas le code testé.
"""

import asyncio
import http.server
import itertools
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from websockets.asyncio.client import connect

PAGES = Path(__file__).parent / "fixtures" / "formulaires"
PAGES_LINKEDIN = PAGES.parent / "linkedin"
"""Servies sous `/linkedin/`."""
HOTES_HTTPS = (
    "job-boards.greenhouse.io",
    "www.linkedin.com",
    "fr.indeed.com",
    "www.hellowork.com",
    "jobs.ashbyhq.com",
    "jobs.lever.co",
    "jobs.smartrecruiters.com",
)
"""Pas tous les hôtes : Chromium enverrait aussi au serveur ses propres requêtes de service."""
_NOMS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome")
_IDS = itertools.count(1)

SPA_FACTICE = """<!doctype html><title>App</title><script>
window.recus = [];
addEventListener("message", (e) => recus.push(e.data));
parent.postMessage({ type: "pret" }, "*");
</script>"""
"""L'app telle que le panneau de l'extension l'affiche (`/candidatures`) : elle note ce qu'elle
reçoit de lui."""

ESPION = """
window.__evenements = [];
for (const type of [
  "focus", "focusin", "blur", "focusout", "beforeinput", "input", "change", "select",
  "keydown", "keypress", "keyup", "compositionstart", "paste", "click", "dblclick",
  "mousedown", "mouseup", "pointerdown", "pointerup", "touchstart", "contextmenu",
  "scroll", "submit", "reset", "invalid", "beforeunload", "pagehide", "hashchange", "popstate",
]) {
  window.addEventListener(type, (e) => window.__evenements.push(type), true);
}
"""
"""Injecté dans une page : note tout événement qu'une lecture n'a pas à y déclencher."""
ETAT = """JSON.stringify({
  evenements: window.__evenements,
  url: location.href,
  historique: history.length,
  navigations: performance.getEntriesByType("navigation").length,
  defilement: [scrollX, scrollY],
  actif: document.activeElement && document.activeElement.tagName,
  valeurs: [...document.querySelectorAll("textarea, input, select")].map((c) => c.value),
  coches: [...document.querySelectorAll("input, [role='radio']")].map(
    (c) => c.checked || c.getAttribute("aria-checked")),
  menus: [...document.querySelectorAll("[aria-expanded]")].map((m) => m.ariaExpanded),
  iframes: [...document.querySelectorAll("iframe")].map((f) => {
    try { return f.contentWindow.__evenements; } catch { return "autre site"; }
  }),
})"""
"""L'état d'une page espionnée, à comparer avant et après une lecture."""


def trouver_chromium() -> str | None:
    if os.environ.get("CHROMIUM"):
        return os.environ["CHROMIUM"]
    return next((chemin for nom in _NOMS if (chemin := shutil.which(nom))), None)


class _Pages(http.server.SimpleHTTPRequestHandler):
    requetes: list[str] = []
    """Tous les chemins demandés au serveur, dans l'ordre (toutes pages confondues)."""

    def do_GET(self) -> None:
        _Pages.requetes.append(self.path)
        chemin = self.path.lstrip("/").split("?")[0]
        job_board = chemin.startswith(("linkedin/", "indeed/", "francetravail/", "hellowork/"))
        dossier = PAGES_LINKEDIN.parent if job_board else PAGES
        fichier = dossier / chemin
        if self.path == "/candidatures":
            self._repondre(SPA_FACTICE)
            return
        if not fichier.is_file() or fichier.suffix != ".html":
            self.send_error(404)
            return
        port = self.server.server_address[1]
        self._repondre(fichier.read_text().replace("{{PORT}}", str(port)))

    def _repondre(self, page: str) -> None:
        corps = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, *args) -> None:
        pass


@dataclass
class Navigateur:
    port_cdp: int
    port_pages: int

    def url(self, page: str) -> str:
        return f"http://127.0.0.1:{self.port_pages}/{page}"

    def url_https(self, hote: str, page: str) -> str:
        assert hote in HOTES_HTTPS
        return f"https://{hote}/{page}"

    @property
    def requetes(self) -> list[str]:
        return _Pages.requetes

    def cibles(self) -> list[dict]:
        return httpx.get(f"http://127.0.0.1:{self.port_cdp}/json/list").json()


def _serveur_https(dossier: Path) -> http.server.ThreadingHTTPServer:
    cle, certificat = dossier / "cle.pem", dossier / "certificat.pem"
    # Sa propre configuration : celle du poste peut manquer.
    configuration = dossier / "openssl.cnf"
    configuration.write_text("[req]\ndistinguished_name = dn\n[dn]\n")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1"]
        + ["-nodes", "-subj", "/CN=test", "-days", "2", "-keyout", cle, "-out", certificat],
        env={**os.environ, "OPENSSL_CONF": str(configuration)},
        check=True,
        capture_output=True,
    )
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexte.load_cert_chain(certificat, cle)
    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
    # Poignée de main dans le fil de chaque connexion, pas dans celui qui les accepte.
    serveur.socket = contexte.wrap_socket(
        serveur.socket, server_side=True, do_handshake_on_connect=False
    )
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return serveur


@contextmanager
def navigateur_headless(extension: Path | None = None) -> Iterator[Navigateur]:
    """`extension` : le dossier d'une extension non empaquetée à charger."""
    binaire = trouver_chromium()
    if binaire is None:
        if os.environ.get("CI"):
            pytest.fail("Chromium introuvable en CI : les tests de lecture du DOM l'exigent")
        pytest.skip("Chromium introuvable (CHROMIUM ou PATH)")
    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    profil = tempfile.mkdtemp(prefix="chromium-test-")
    serveur_https = _serveur_https(Path(profil))
    port_https = serveur_https.server_address[1]
    regles = ", ".join(f"MAP {hote}:443 127.0.0.1:{port_https}" for hote in HOTES_HTTPS)
    processus = subprocess.Popen(
        [
            binaire,
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={profil}",
            "--site-per-process",
            "--no-first-run",
            "--no-default-browser-check",
            *(
                ["--disable-extensions"]
                if extension is None
                else [
                    f"--load-extension={extension}",
                    "--disable-features=DisableLoadExtensionCommandLineSwitch",
                ]
            ),
            f"--host-resolver-rules={regles}",
            "--ignore-certificate-errors",
            "--no-sandbox",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        fichier_port = Path(profil) / "DevToolsActivePort"
        limite = time.monotonic() + 20
        while not fichier_port.exists() or not fichier_port.read_text().strip():
            if time.monotonic() > limite or processus.poll() is not None:
                pytest.fail("Chromium n'a pas ouvert son port de débogage")
            time.sleep(0.05)
        yield Navigateur(int(fichier_port.read_text().split()[0]), serveur.server_address[1])
    finally:
        processus.kill()
        processus.wait()
        serveur.shutdown()
        serveur_https.shutdown()
        shutil.rmtree(profil, ignore_errors=True)


async def _commande(url_ws: str, methode: str, params: dict | None = None) -> dict:
    async with connect(url_ws, max_size=None) as ws:
        identifiant = next(_IDS)
        await ws.send(json.dumps({"id": identifiant, "method": methode, "params": params or {}}))
        while True:
            message = json.loads(await ws.recv())
            if message.get("id") == identifiant:
                if "error" in message:
                    raise RuntimeError(message["error"])
                return message["result"]


def _ws_de(navigateur: Navigateur, cible: str) -> str:
    return f"ws://127.0.0.1:{navigateur.port_cdp}/devtools/page/{cible}"


async def evaluer(navigateur: Navigateur, cible: str, expression: str):
    """Évalue `expression` dans le monde de la page (celui de ses scripts)."""
    resultat = await _commande(
        _ws_de(navigateur, cible),
        "Runtime.evaluate",
        {"expression": expression, "returnByValue": True, "awaitPromise": True},
    )
    return resultat["result"].get("value")


async def fermer_les_onglets(navigateur: Navigateur) -> None:
    """Ferme les onglets ouverts par les tests précédents (sauf un `about:blank`)."""
    version = httpx.get(f"http://127.0.0.1:{navigateur.port_cdp}/json/version").json()
    pages = [c for c in navigateur.cibles() if c["type"] == "page"]
    for cible in pages:
        if cible["url"] != "about:blank":
            await _commande(
                version["webSocketDebuggerUrl"], "Target.closeTarget", {"targetId": cible["id"]}
            )


async def ouvrir_url(navigateur: Navigateur, url: str) -> str:
    """Ouvre `url` dans un nouvel onglet, sans attendre son chargement."""
    version = httpx.get(f"http://127.0.0.1:{navigateur.port_cdp}/json/version").json()
    cree = await _commande(version["webSocketDebuggerUrl"], "Target.createTarget", {"url": url})
    return cree["targetId"]


async def ouvrir(navigateur: Navigateur, page: str, *, script_avant: str | None = None) -> str:
    """Ouvre `page` dans un nouvel onglet et attend son chargement (iframes comprises) ;
    `script_avant` s'exécute dans chaque document avant ses propres scripts."""
    version = httpx.get(f"http://127.0.0.1:{navigateur.port_cdp}/json/version").json()
    cible = (
        await _commande(
            version["webSocketDebuggerUrl"], "Target.createTarget", {"url": "about:blank"}
        )
    )["targetId"]
    async with connect(_ws_de(navigateur, cible), max_size=None) as ws:

        async def envoyer(methode: str, params: dict) -> dict:
            identifiant = next(_IDS)
            await ws.send(json.dumps({"id": identifiant, "method": methode, "params": params}))
            while True:
                message = json.loads(await ws.recv())
                if message.get("id") == identifiant:
                    return message

        if script_avant:
            await envoyer("Page.enable", {})
            await envoyer("Page.addScriptToEvaluateOnNewDocument", {"source": script_avant})
        await envoyer("Page.navigate", {"url": navigateur.url(page)})
        for _ in range(200):
            etat = await envoyer(
                "Runtime.evaluate",
                {
                    "expression": "document.readyState === 'complete' && location.href",
                    "returnByValue": True,
                },
            )
            if etat["result"]["result"].get("value") == navigateur.url(page):
                break
            await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)  # les iframes d'un autre site finissent de s'attacher
    return cible


async def taper(navigateur: Navigateur, cible: str, identifiant: str, texte: str) -> None:
    """L'utilisateur tape `texte` dans le champ `identifiant` : focus, puis `Input.insertText`, qui
    émet des événements `input` de confiance (`isTrusted`), comme une vraie frappe."""
    ws = _ws_de(navigateur, cible)
    await _commande(
        ws,
        "Runtime.evaluate",
        {"expression": f"document.getElementById({json.dumps(identifiant)}).focus()"},
    )
    await _commande(ws, "Input.insertText", {"text": texte})
