import logging

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from starlette.websockets import WebSocketDisconnect

from assistant_emploi.config import Settings
from assistant_emploi.web.app import create_app

LOGIN = "persona@example.test"


def _client(**config) -> TestClient:
    settings = Settings(_env_file=None, **config)
    return TestClient(create_app(job_queue=App(connector=InMemoryConnector()), settings=settings))


def _strict() -> TestClient:
    return _client(auth_mode="tailscale", tailscale_login=LOGIN)


def test_en_tete_absent_refuse_en_403():
    reponse = _strict().get("/inconnu")

    assert reponse.status_code == 403


def test_en_tete_faux_refuse_en_403():
    reponse = _strict().get("/inconnu", headers={"Tailscale-User-Login": "autre@example.test"})

    assert reponse.status_code == 403


def test_en_tete_correct_est_accepte():
    reponse = _strict().get("/inconnu", headers={"Tailscale-User-Login": LOGIN})

    assert reponse.status_code == 404  # passé l'auth, la route n'existe simplement pas


def test_login_non_configure_refuse_tout_en_mode_strict():
    client = _client()  # ni AUTH_MODE ni TAILSCALE_LOGIN : mode strict par défaut

    assert client.get("/inconnu").status_code == 403
    assert client.get("/inconnu", headers={"Tailscale-User-Login": ""}).status_code == 403


def test_mode_dev_donne_une_identite_fixe_et_un_warning_au_demarrage(caplog):
    with caplog.at_level(logging.WARNING):
        client = _client(auth_mode="dev")

    assert client.get("/inconnu").status_code == 404  # pas d'en-tête requis
    assert any("dev" in message for message in caplog.messages)


def test_mode_demo_est_refuse_au_demarrage():
    with pytest.raises(RuntimeError, match="demo"):
        _client(auth_mode="demo")


def test_healthz_est_exempte_de_lauthentification():
    reponse = _strict().get("/healthz")

    assert reponse.status_code == 200


def test_metrics_est_exempte_de_lauthentification():
    # La route /metrics arrive avec #21 : ici on vérifie seulement que l'auth ne la barre pas.
    reponse = _strict().get("/metrics")

    assert reponse.status_code == 404


def test_les_exemptions_sont_une_liste_fixe():
    client = _strict()

    for chemin in ("/healthz/", "/healthz/x", "/metrics/x", "/Healthz", "//healthz"):
        assert client.get(chemin).status_code == 403, chemin


AUTH = {"Tailscale-User-Login": LOGIN}


def _post(client: TestClient, **kwargs):
    kwargs.setdefault("json", {"nom": "Persona"})
    kwargs["headers"] = {**AUTH, **kwargs.get("headers", {})}
    return client.post("/travaux/demo", **kwargs)


def test_post_same_origin_est_accepte():
    assert _post(_strict(), headers={"Sec-Fetch-Site": "same-origin"}).status_code == 202


@pytest.mark.parametrize("site", ["cross-site", "same-site", "none"])
def test_post_dont_sec_fetch_site_nest_pas_same_origin_est_refuse(site):
    assert _post(_strict(), headers={"Sec-Fetch-Site": site}).status_code == 403


def test_sans_sec_fetch_site_repli_sur_origin_identique_accepte():
    reponse = _post(_strict(), headers={"Origin": "http://testserver"})

    assert reponse.status_code == 202


def test_sans_sec_fetch_site_origin_tierce_refusee():
    reponse = _post(_strict(), headers={"Origin": "https://evil.example.test"})

    assert reponse.status_code == 403


def test_sans_sec_fetch_site_ni_origin_refuse():
    assert _post(_strict()).status_code == 403


def test_get_nest_pas_soumis_au_controle_cross_site():
    reponse = _strict().get("/inconnu", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

    assert reponse.status_code == 404


def test_formulaire_non_json_refuse_meme_same_origin():
    reponse = _strict().post(
        "/travaux/demo",
        data={"nom": "Persona"},
        headers={**AUTH, "Sec-Fetch-Site": "same-origin"},
    )

    assert reponse.status_code == 415


def test_texte_brut_non_json_refuse():
    reponse = _strict().post(
        "/travaux/demo",
        content='{"nom": "Persona"}',
        headers={**AUTH, "Sec-Fetch-Site": "same-origin", "Content-Type": "text/plain"},
    )

    assert reponse.status_code == 415


def test_auth_mode_vide_donne_le_mode_strict_sans_log_derreur(caplog):
    # `.env.example` livre `AUTH_MODE=` vide : c'est le cas normal, pas une erreur.
    with caplog.at_level(logging.ERROR):
        client = _client(auth_mode="", tailscale_login=LOGIN)

    assert client.get("/inconnu").status_code == 403
    assert client.get("/inconnu", headers=AUTH).status_code == 404
    assert not any("AUTH_MODE" in m for m in caplog.messages)


@pytest.mark.parametrize("valeur", ["tailscale_typo", "DEV"])
def test_auth_mode_errone_donne_le_mode_strict_avec_un_log_derreur(valeur, caplog):
    with caplog.at_level(logging.ERROR):
        client = _client(auth_mode=valeur, tailscale_login=LOGIN)

    assert client.get("/inconnu").status_code == 403
    assert client.get("/inconnu", headers=AUTH).status_code == 404
    assert any("AUTH_MODE" in m for m in caplog.messages)


ORIGINE_PUBLIQUE = "https://aspire.example.test:8444"


def test_origin_publique_https_derriere_un_proxy_http_est_acceptee():
    # Derrière `tailscale serve`, uvicorn voit du http : seul PUBLIC_ORIGIN fait foi.
    client = _client(auth_mode="tailscale", tailscale_login=LOGIN, public_origin=ORIGINE_PUBLIQUE)

    reponse = _post(client, headers={"Origin": ORIGINE_PUBLIQUE})

    assert reponse.status_code == 202


def test_sans_public_origin_origin_https_derriere_proxy_http_est_refusee():
    reponse = _post(_strict(), headers={"Origin": ORIGINE_PUBLIQUE})

    assert reponse.status_code == 403


def test_avec_public_origin_lorigine_du_host_nest_plus_acceptee():
    client = _client(auth_mode="tailscale", tailscale_login=LOGIN, public_origin=ORIGINE_PUBLIQUE)

    assert _post(client, headers={"Origin": "http://testserver"}).status_code == 403


def test_post_daction_sans_corps_passe_le_controle_de_type_mais_pas_le_csrf():
    client = _strict()

    ok = client.post("/travaux/inconnu", headers={**AUTH, "Sec-Fetch-Site": "same-origin"})
    cross = client.post("/travaux/inconnu", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

    assert ok.status_code == 404  # ni 415 ni 403 : la route n'existe simplement pas
    assert cross.status_code == 403


def test_delete_sans_corps_passe_le_controle_de_type_mais_pas_le_csrf():
    client = _strict()

    ok = client.delete("/travaux/demo", headers={**AUTH, "Sec-Fetch-Site": "same-origin"})
    cross = client.delete("/travaux/demo", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

    assert ok.status_code == 405
    assert cross.status_code == 403


def test_options_cross_site_est_refuse():
    reponse = _strict().options("/offres", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

    assert reponse.status_code == 403


def test_head_nest_pas_soumis_au_controle_cross_site():
    reponse = _strict().head("/healthz")

    assert reponse.status_code in (200, 405)  # exempté et sans CSRF


def _client_ws(**config) -> TestClient:
    client = _client(**config)

    @client.app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_text("ok")
        await websocket.close()

    return client


def test_websocket_sans_en_tete_est_refusee():
    client = _client_ws(auth_mode="tailscale", tailscale_login=LOGIN)

    with (
        pytest.raises(WebSocketDisconnect) as erreur,
        client.websocket_connect("/ws", headers={"Sec-Fetch-Site": "same-origin"}),
    ):
        pass

    assert erreur.value.code == 1008


def test_websocket_authentifiee_same_origin_est_acceptee():
    client = _client_ws(auth_mode="tailscale", tailscale_login=LOGIN)

    with client.websocket_connect("/ws", headers={**AUTH, "Sec-Fetch-Site": "same-origin"}) as ws:
        assert ws.receive_text() == "ok"


def test_websocket_cross_site_est_refusee():
    client = _client_ws(auth_mode="tailscale", tailscale_login=LOGIN)

    with (
        pytest.raises(WebSocketDisconnect) as erreur,
        client.websocket_connect("/ws", headers={**AUTH, "Sec-Fetch-Site": "cross-site"}),
    ):
        pass

    assert erreur.value.code == 1008
