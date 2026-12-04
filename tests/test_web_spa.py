import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from assistant_emploi.config import Settings, chemin_dist_par_defaut
from assistant_emploi.db import get_session

PAGE = "<!doctype html><title>Coquille de la SPA</title>"
NAVIGATION = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "index.html").write_text(PAGE)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app-abc123.js").write_text("console.log('spa')")
    (tmp_path / "manifest.webmanifest").write_text('{"display": "standalone"}')
    (tmp_path / "sw.js").write_text("self.addEventListener('push', () => {})")
    return tmp_path


@pytest.fixture
def client(creer_app, dist):
    app = creer_app(auth_mode="dev", frontend_dist=dist)

    # Route d'API à venir (#68) : même chemin qu'une route de la SPA, sous /api.
    # `GET /api/offres/{id}` (#46) et `POST /api/candidatures` (#45) existent déjà.
    @app.post("/api/labels")
    def label() -> dict[str, str]:
        return {"statut": "enregistre"}

    return TestClient(app, headers={"Sec-Fetch-Site": "same-origin"})


def test_la_racine_sert_la_spa(client):
    reponse = client.get("/", headers=NAVIGATION)

    assert reponse.status_code == 200
    assert reponse.text == PAGE
    assert reponse.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize(
    "chemin", ["/offres/123", "/candidatures", "/a-confirmer/7", "/tri", "/labels"]
)
def test_une_route_profonde_rechargee_renvoie_la_spa(client, chemin):
    reponse = client.get(chemin, headers=NAVIGATION)

    assert reponse.status_code == 200
    assert reponse.text == PAGE


def test_la_spa_ne_depend_pas_de_laccept_du_navigateur(client):
    assert client.get("/offres/123").text == PAGE
    assert client.head("/offres/123").status_code == 200


def test_une_route_dapi_de_meme_nom_que_la_spa_reste_a_lapi(client, engine):
    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test

    reponse = client.get("/api/offres/123", headers=NAVIGATION)

    assert reponse.status_code == 404
    assert reponse.json() == {"detail": "Offre inconnue ou pas encore évaluée"}
    assert client.post("/api/labels").json() == {"statut": "enregistre"}


def test_les_fichiers_statiques_sont_servis_tels_quels(client):
    assert client.get("/manifest.webmanifest").json() == {"display": "standalone"}
    assert client.get("/assets/app-abc123.js").text == "console.log('spa')"


def test_la_coquille_nest_pas_mise_en_cache_mais_les_assets_hachees_le_sont(client):
    coquille = client.get("/tri", headers=NAVIGATION)
    asset = client.get("/assets/app-abc123.js")

    assert coquille.headers["cache-control"] == "no-cache"
    assert "immutable" in asset.headers["cache-control"]


def test_les_routes_techniques_restent_a_la_racine(client):
    assert client.get("/healthz", headers=NAVIGATION).json() == {"status": "ok"}
    assert client.head("/healthz").status_code == 405  # pas de repli SPA sur une route technique


@pytest.mark.parametrize("accept", ["application/json", NAVIGATION["Accept"]])
def test_une_route_dapi_inconnue_reste_un_404_json_meme_pour_un_navigateur(client, accept):
    reponse = client.get("/api/inconnu", headers={"Accept": accept})

    assert reponse.status_code == 404
    assert reponse.json() == {"detail": "Not Found"}


def test_un_asset_manquant_est_un_404_et_non_la_spa(client):
    reponse = client.get("/assets/absent.js", headers=NAVIGATION)

    assert reponse.status_code == 404


def test_un_post_hors_api_nest_pas_repondu_par_la_spa(client):
    reponse = client.post("/inconnu", json={})

    assert reponse.status_code == 404
    assert reponse.json() == {"detail": "Not Found"}


def test_sans_build_de_la_spa_lapp_demarre_avertit_et_repond_404(creer_app, tmp_path, caplog):
    with caplog.at_level("WARNING"):
        app = creer_app(auth_mode="dev", frontend_dist=tmp_path / "absent")

    assert TestClient(app).get("/tri", headers=NAVIGATION).status_code == 404
    assert any("SPA" in message for message in caplog.messages)


def test_le_build_par_defaut_est_un_chemin_absolu():
    assert chemin_dist_par_defaut().is_absolute()
    assert Settings(_env_file=None).frontend_dist == chemin_dist_par_defaut()


def test_le_service_worker_est_revalide_a_chaque_chargement(client):
    reponse = client.get("/sw.js")

    assert reponse.status_code == 200
    assert reponse.headers["cache-control"] == "no-cache"
