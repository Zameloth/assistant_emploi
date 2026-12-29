"""L'extension construite, chargée dans un vrai Chromium headless, et son panneau ouvert comme un
onglet sur une app factice qui note ses réponses : le test joue la SPA."""

import asyncio
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from chromium_support import Navigateur, evaluer, fermer_les_onglets, ouvrir_url

EXTENSION = Path(__file__).resolve().parents[1] / "extension"
CONSTRUIRE = """import { build } from "wxt";
await build({ browser: "chrome", outDir: process.argv[1] });"""
DOSSIER = "Pixelia_2026-12-03"


@dataclass
class Panneau:
    """Le panneau ouvert, vu de l'app qu'il affiche."""

    navigateur: Navigateur
    spa: str
    """La cible CDP de l'iframe de l'app."""

    async def demander(self, message: dict, reponse: str) -> dict:
        """L'app envoie `message` au panneau et attend le message de type `reponse`."""
        await evaluer(
            self.navigateur, self.spa, f"recus = []; parent.postMessage({json.dumps(message)}, '*')"
        )
        expression = f"JSON.stringify(recus.find((m) => m.type === {json.dumps(reponse)}) ?? null)"
        limite = time.monotonic() + 10
        while time.monotonic() < limite:
            recu = json.loads(await evaluer(self.navigateur, self.spa, expression))
            if recu is not None:
                return recu
            await asyncio.sleep(0.05)
        raise AssertionError(f"pas de réponse {reponse} du panneau")

    async def ouvrir(self, page: str) -> str:
        """« Ouvrir l'Offre » sur `page`, ou sur une adresse entière ; renvoie la cible CDP de
        l'onglet, une fois chargé."""
        url = page if "://" in page else self.navigateur.url(page)
        ouverture = await self.demander(
            {"type": "ouvrir", "dossier": DOSSIER, "url": url}, "ouverture"
        )
        assert ouverture["erreur"] is None
        return await attendre(self.navigateur, lambda c: c["type"] == "page" and c["url"] == url)

    async def lire_offre(self, page: str) -> dict:
        url = self.navigateur.url(page)
        recu = await self.demander({"type": "lire_offre", "url": url}, "offre_lue")
        assert recu["erreur"] is None
        return recu["offre"]

    async def lire(self) -> dict:
        recu = await self.demander({"type": "lire", "dossier": DOSSIER}, "lecture")
        assert recu["erreur"] is None
        return recu["lecture"]


async def attendre(navigateur: Navigateur, critere) -> str:
    """L'identifiant de la première cible qui répond au critère, son document chargé."""
    limite = time.monotonic() + 10
    while time.monotonic() < limite:
        cible = next((c["id"] for c in navigateur.cibles() if critere(c)), None)
        if cible and await evaluer(navigateur, cible, "document.readyState") == "complete":
            await asyncio.sleep(0.3)  # les iframes d'un autre site finissent de s'attacher
            return cible
        await asyncio.sleep(0.05)
    raise AssertionError("cible introuvable")


def construire(sortie: Path, hotes: list[str]) -> Path:
    """Construit l'extension dans `sortie`, avec la permission sur `hotes` : `activeTab` ne
    s'obtient que par un vrai clic sur l'icône."""
    if not (EXTENSION / "node_modules").is_dir():
        if os.environ.get("CI"):
            pytest.fail("extension/node_modules absent en CI : `npm ci` dans extension/")
        pytest.skip("extension/node_modules absent (`npm ci` dans extension/)")
    subprocess.run(
        ["node", "--input-type=module", "-e", CONSTRUIRE, str(sortie)],
        cwd=EXTENSION,
        check=True,
        capture_output=True,
    )
    construite = sortie / "chrome-mv3"
    donner_acces(construite, hotes)
    return construite


def donner_acces(construite: Path, hotes: list[str]) -> None:
    manifest = construite / "manifest.json"
    contenu = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**contenu, "host_permissions": hotes}))


def ouvrir_panneau(chromium: Navigateur, construite: Path) -> Panneau:
    # L'identifiant d'une extension non empaquetée : le SHA-256 de son chemin, en lettres a à p.
    empreinte = hashlib.sha256(str(construite).encode()).hexdigest()[:32]
    identifiant = "".join(chr(ord("a") + int(c, 16)) for c in empreinte)

    async def ouvrir_le_panneau() -> Panneau:
        await fermer_les_onglets(chromium)
        url = f"chrome-extension://{identifiant}/sidepanel.html"
        await ouvrir_url(chromium, url)
        onglet = await attendre(chromium, lambda c: c["url"] == url)
        app = f"http://127.0.0.1:{chromium.port_pages}"
        await evaluer(
            chromium,
            onglet,
            f"chrome.storage.local.clear().then(() => chrome.storage.session.clear())"
            f".then(() => chrome.storage.local.set({{ adresseApp: {json.dumps(app)} }}))",
        )
        spa = await attendre(
            chromium, lambda c: c["type"] == "iframe" and c["url"] == f"{app}/candidatures"
        )
        return Panneau(chromium, spa)

    return asyncio.run(ouvrir_le_panneau())
