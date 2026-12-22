"""« Enregistrer cette page » (#95) : un instantané du DOM de l'onglet actif et de ses iframes,
rangé hors du dépôt public, d'où s'écrivent à la main les fixtures anonymisées des adaptateurs."""

import asyncio
import subprocess
from datetime import datetime

import pytest
from chromium_support import Navigateur, fermer_les_onglets, navigateur_headless, ouvrir

from assistant_emploi.horloge import PARIS
from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.instantane import DossierPublic, enregistrer_la_page

MOMENT = datetime(2026, 12, 22, 14, 30, 5, tzinfo=PARIS)


@pytest.fixture(scope="module")
def chromium():
    with navigateur_headless() as navigateur:
        yield navigateur


@pytest.fixture
def navigateur(chromium: Navigateur) -> Navigateur:
    asyncio.run(fermer_les_onglets(chromium))
    return chromium


def _enregistrer(navigateur: Navigateur, vers):
    cdp = CdpWebSocket("127.0.0.1", navigateur.port_cdp)
    return asyncio.run(enregistrer_la_page(cdp, vers, moment=MOMENT))


def test_range_la_page_et_ses_iframes_dans_un_dossier_date(navigateur, tmp_path):
    asyncio.run(ouvrir(navigateur, "page-carriere.html"))

    dossier = _enregistrer(navigateur, tmp_path)

    assert dossier == tmp_path / "20261222-143005_127.0.0.1"
    assert sorted(f.name for f in dossier.iterdir()) == [
        "cadre-1.html",
        "cadre-2.html",
        "page.html",
        "urls.txt",
    ]
    page = (dossier / "page.html").read_text()
    assert page.startswith("<!DOCTYPE html>")
    assert "<title>Rejoignez Pixelia</title>" in page
    urls = (dossier / "urls.txt").read_text().splitlines()
    assert urls[0] == f"page.html {navigateur.url('page-carriere.html')}"
    cadres = {ligne.split(" ", 1)[1] for ligne in urls[1:]}
    assert cadres == {
        navigateur.url("bandeau.html"),
        f"http://localhost:{navigateur.port_pages}/formulaire-integre.html",
    }
    integre = next(dossier / ligne.split(" ")[0] for ligne in urls if "formulaire-integre" in ligne)
    assert "En quoi ce poste correspond-il" in integre.read_text()


def test_refuse_un_dossier_d_un_depot_git(navigateur, tmp_path):
    asyncio.run(ouvrir(navigateur, "greenhouse.html"))
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    (tmp_path / "tests").mkdir()

    with pytest.raises(DossierPublic):
        _enregistrer(navigateur, tmp_path / "tests")

    assert list((tmp_path / "tests").iterdir()) == []
