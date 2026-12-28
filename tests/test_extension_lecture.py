"""« Lire cette page », « Enregistrer cette page » (#126) et « Lire cette Offre » (#128) par
l'extension : l'extension construite, chargée dans un vrai Chromium headless, lit les mêmes pages
que l'adaptateur CDP de `pilote`, et les mêmes textes d'Offre que le worker.

Le panneau est ouvert comme un onglet, sur une app factice qui note ses réponses. `activeTab` ne
s'obtient que par un vrai clic sur l'icône : le manifest de test reçoit à la place la permission
d'hôte de `127.0.0.1` (la page), avec ou sans celle de `localhost` (l'iframe d'un autre site)."""

import asyncio
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from chromium_support import (
    ESPION,
    ETAT,
    PAGES,
    PAGES_LINKEDIN,
    Navigateur,
    evaluer,
    fermer_les_onglets,
    navigateur_headless,
    ouvrir_url,
)

from assistant_emploi.collecte.linkedin_texte import CLASSE_DESCRIPTION
from assistant_emploi.collecte.page import lire_extrait_de_page, lire_page
from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.port import CadreEnregistre, PageLue
from assistant_emploi.redaction.questions_page import questions_de_la_page

EXTENSION = Path(__file__).resolve().parents[1] / "extension"
CONSTRUIRE = """import { build } from "wxt";
await build({ browser: "chrome", outDir: process.argv[1] });"""
DOSSIER = "Pixelia_2026-12-03"
PAGE = "http://127.0.0.1/*"
IFRAME = "http://localhost/*"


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
        """« Ouvrir l'Offre » sur `page` ; renvoie la cible CDP de l'onglet, une fois chargé."""
        url = self.navigateur.url(page)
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


@pytest.fixture(scope="module")
def construite(tmp_path_factory) -> Path:
    if not (EXTENSION / "node_modules").is_dir():
        if os.environ.get("CI"):
            pytest.fail("extension/node_modules absent en CI : `npm ci` dans extension/")
        pytest.skip("extension/node_modules absent (`npm ci` dans extension/)")
    sortie = tmp_path_factory.mktemp("extension")
    subprocess.run(
        ["node", "--input-type=module", "-e", CONSTRUIRE, str(sortie)],
        cwd=EXTENSION,
        check=True,
        capture_output=True,
    )
    return sortie / "chrome-mv3"


@pytest.fixture(scope="module", params=[[PAGE, IFRAME]], ids=["avec-permission"])
def chromium(request, construite):
    manifest = construite / "manifest.json"
    contenu = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**contenu, "host_permissions": request.param}))
    with navigateur_headless(construite) as navigateur:
        yield navigateur


sans_permission_sur_l_iframe = pytest.mark.parametrize(
    "chromium", [[PAGE]], ids=["sans-permission"], indirect=True
)


@pytest.fixture
def panneau(chromium: Navigateur, construite) -> Panneau:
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


class _TrieurQuiGardeTout:
    async def trier(self, champs):
        return list(range(len(champs)))


def _pilote(navigateur: Navigateur) -> CdpWebSocket:
    return CdpWebSocket("127.0.0.1", navigateur.port_cdp)


def _par_document(page: PageLue) -> PageLue:
    """L'ordre des iframes n'est pas défini, celui des champs dans chaque document l'est."""
    return page.model_copy(update={"champs": sorted(page.champs, key=lambda c: c.document)})


@pytest.mark.parametrize("nom", sorted(p.name for p in PAGES.glob("*.html")))
def test_lit_les_memes_questions_que_le_pilote(panneau, nom):
    async def scenario():
        onglet = await panneau.ouvrir(nom)
        lecture = await panneau.lire()
        lue = _par_document(PageLue.model_validate(lecture["page"]))
        reference = _par_document(await _pilote(panneau.navigateur).lire_page(onglet))
        trieur = _TrieurQuiGardeTout()
        return (
            lecture,
            (lue, await questions_de_la_page(lue, trieur)),
            (reference, await questions_de_la_page(reference, trieur)),
        )

    lecture, extension, pilote = asyncio.run(scenario())

    assert extension == pilote
    assert extension[0].champs
    assert (lecture["repli"], lecture["cadres_ignores"]) == (None, [])


@sans_permission_sur_l_iframe
def test_une_iframe_d_une_autre_origine_sans_permission_est_ignoree_et_signalee(panneau):
    async def scenario():
        await panneau.ouvrir("page-carriere.html")
        return await panneau.lire()

    lecture = asyncio.run(scenario())

    navigateur = panneau.navigateur
    assert {c["document"] for c in lecture["page"]["champs"]} == {navigateur.url("bandeau.html")}
    assert lecture["cadres_ignores"] == [f"localhost:{navigateur.port_pages}"]


def test_enregistre_les_memes_cadres_que_le_pilote(panneau):
    async def scenario():
        onglet = await panneau.ouvrir("page-carriere.html")
        recu = await panneau.demander({"type": "enregistrer", "dossier": DOSSIER}, "instantane")
        return recu["instantane"]["cadres"], await _pilote(panneau.navigateur).instantane(onglet)

    cadres, reference = asyncio.run(scenario())

    principal, *iframes = [CadreEnregistre.model_validate(c) for c in cadres]
    assert principal == reference[0]
    assert len(iframes) == 2
    assert sorted(iframes, key=lambda c: c.url) == sorted(reference[1:], key=lambda c: c.url)


MUTATIONS = """
window.__mutations = 0;
window.__html = document.documentElement.outerHTML;
new MutationObserver((m) => { window.__mutations += m.length; }).observe(document, {
  subtree: true, childList: true, attributes: true, characterData: true,
});
"""
INTACT = "__mutations === 0 && __html === document.documentElement.outerHTML"


@pytest.mark.parametrize("nom", ["greenhouse.html", "workday.html", "page-carriere.html"])
def test_lire_et_enregistrer_ne_modifient_pas_la_page(panneau, nom):
    navigateur = panneau.navigateur

    async def scenario():
        onglet = await panneau.ouvrir(nom)
        cadres = [onglet, *(c["id"] for c in navigateur.cibles() if c.get("parentId") == onglet)]
        for cadre in cadres:
            await evaluer(navigateur, cadre, ESPION + MUTATIONS)
        avant = [await evaluer(navigateur, cadre, ETAT) for cadre in cadres]
        requetes_avant = len(navigateur.requetes)
        await panneau.lire()
        await panneau.demander({"type": "enregistrer", "dossier": DOSSIER}, "instantane")
        await panneau.lire_offre(nom)
        await asyncio.sleep(0.3)
        apres = [await evaluer(navigateur, cadre, ETAT) for cadre in cadres]
        intacts = [await evaluer(navigateur, cadre, INTACT) for cadre in cadres]
        return avant, apres, intacts, navigateur.requetes[requetes_avant:]

    avant, apres, intacts, requetes = asyncio.run(scenario())

    assert len(avant) == (2 if nom == "page-carriere.html" else 1)
    assert apres == avant
    assert intacts == [True] * len(avant)
    assert requetes == []


def _offre_lue(panneau, page: str) -> dict:
    async def scenario():
        await panneau.ouvrir(page)
        return await panneau.lire_offre(page)

    return asyncio.run(scenario())


@pytest.mark.parametrize(
    "nom", ["offre_json_ld.html", "offre_sans_json_ld.html", "guest_offre.html"]
)
def test_lit_le_meme_texte_d_offre_que_le_worker(panneau, nom):
    lue = _offre_lue(panneau, f"linkedin/{nom}")

    html = (PAGES_LINKEDIN / nom).read_text()
    worker = lire_page(html, classes_blocs=(CLASSE_DESCRIPTION,))
    attendu = (worker.offre and worker.offre.texte) or worker.blocs[CLASSE_DESCRIPTION]
    assert lire_extrait_de_page(lue["json_ld"], lue["description"]).texte == attendu


def test_lit_l_offre_d_une_page_linkedin_connectee(panneau):
    lue = _offre_lue(panneau, "linkedin/offre_connectee.html")

    texte = lire_extrait_de_page(lue["json_ld"], lue["description"]).texte
    assert texte == "À propos de l'offre\nVous entraînez des modèles.\nPython"


@pytest.mark.parametrize("nom", ["authwall.html", "description_vide.html"])
def test_une_page_sans_description_ne_donne_aucun_texte(panneau, nom):
    lue = _offre_lue(panneau, f"linkedin/{nom}")

    assert lire_extrait_de_page(lue["json_ld"], lue["description"]).texte is None


def test_ne_preleve_que_l_offre_dans_la_page(panneau):
    """Rien du compte connecté ni des autres Offres ne part vers l'app."""
    lue = _offre_lue(panneau, "linkedin/offre_connectee.html")

    assert set(lue) == {"url", "json_ld", "description"}
    assert lue["json_ld"] == []
    assert "Camille" not in lue["description"]
    assert "Offre similaire" not in lue["description"]
