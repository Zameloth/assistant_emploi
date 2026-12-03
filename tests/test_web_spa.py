import pytest
from fastapi.testclient import TestClient
from procrastinate import App
from procrastinate.testing import InMemoryConnector

from assistant_emploi.config import Settings
from assistant_emploi.web.app import create_app

PAGE = "<!doctype html><title>Coquille de la SPA</title>"
NAVIGATION = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "index.html").write_text(PAGE)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app-abc123.js").write_text("console.log('spa')")
    (tmp_path / "manifest.webmanifest").write_text('{"display": "standalone"}')
    return tmp_path


@pytest.fixture
def client(dist):
    settings = Settings(_env_file=None, auth_mode="dev", frontend_dist=dist)
    app = create_app(job_queue=App(connector=InMemoryConnector()), settings=settings)
    return TestClient(app, headers={"Sec-Fetch-Site": "same-origin"})


def test_la_racine_sert_la_spa(client):
    reponse = client.get("/", headers=NAVIGATION)

    assert reponse.status_code == 200
    assert reponse.text == PAGE
    assert reponse.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("chemin", ["/offres/123", "/a-confirmer/7", "/tri", "/labels"])
def test_une_route_profonde_rechargee_renvoie_la_spa(client, chemin):
    reponse = client.get(chemin, headers=NAVIGATION)

    assert reponse.status_code == 200
    assert reponse.text == PAGE


def test_les_fichiers_statiques_sont_servis_tels_quels(client):
    assert client.get("/manifest.webmanifest").json() == {"display": "standalone"}
    assert client.get("/assets/app-abc123.js").text == "console.log('spa')"


def test_la_coquille_nest_pas_mise_en_cache_mais_les_assets_hachees_le_sont(client):
    coquille = client.get("/tri", headers=NAVIGATION)
    asset = client.get("/assets/app-abc123.js")

    assert coquille.headers["cache-control"] == "no-cache"
    assert "immutable" in asset.headers["cache-control"]


def test_les_routes_de_lapi_restent_servies_par_lapi(client):
    assert client.get("/healthz", headers=NAVIGATION).json() == {"status": "ok"}


def test_une_route_dapi_inconnue_reste_un_404_json(client):
    reponse = client.get("/travaux/inconnu", headers={"Accept": "application/json"})

    assert reponse.status_code == 404
    assert reponse.json() == {"detail": "Not Found"}


def test_un_asset_manquant_est_un_404_et_non_la_spa(client):
    reponse = client.get("/assets/absent.js", headers=NAVIGATION)

    assert reponse.status_code == 404


def test_un_post_inconnu_nest_pas_repondu_par_la_spa(client):
    reponse = client.post("/inconnu", json={})

    assert reponse.status_code in (404, 405)
    assert reponse.text != PAGE


def test_sans_build_de_la_spa_lapp_demarre_et_repond_404(tmp_path):
    settings = Settings(_env_file=None, auth_mode="dev", frontend_dist=tmp_path / "absent")
    app = create_app(job_queue=App(connector=InMemoryConnector()), settings=settings)

    assert TestClient(app).get("/tri", headers=NAVIGATION).status_code == 404
