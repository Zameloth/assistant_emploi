import logging

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

LOGIN = "persona@example.test"


_creer_app = None


@pytest.fixture(autouse=True)
def _brancher_creer_app(creer_app):
    global _creer_app
    _creer_app = creer_app


def _client(**config) -> TestClient:
    return TestClient(_creer_app(**config))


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


def test_metrics_est_exempte_de_lauthentification(engine_du_processus):
    reponse = _strict().get("/metrics")

    assert reponse.status_code == 200


def test_les_exemptions_sont_une_liste_fixe():
    client = _strict()

    for chemin in ("/healthz/", "/healthz/x", "/metrics/x", "/Healthz", "//healthz"):
        assert client.get(chemin).status_code == 403, chemin


AUTH = {"Tailscale-User-Login": LOGIN}


def _post(client: TestClient, **kwargs):
    kwargs.setdefault("json", {"nom": "Persona"})
    kwargs["headers"] = {**AUTH, **kwargs.get("headers", {})}
    return client.post("/api/travaux/demo", **kwargs)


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
        "/api/travaux/demo",
        data={"nom": "Persona"},
        headers={**AUTH, "Sec-Fetch-Site": "same-origin"},
    )

    assert reponse.status_code == 415


def test_texte_brut_non_json_refuse():
    reponse = _strict().post(
        "/api/travaux/demo",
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


# L'extension navigateur (amendement de l'ADR 0003) : ses origines exactes, une par navigateur.
FIREFOX = "moz-extension://3f1c2b7a-5d4e-4c3b-9a8f-0123456789ab"
CHROME = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
AUTRE_FIREFOX = "moz-extension://00000000-5d4e-4c3b-9a8f-0123456789ab"
AUTRE_CHROME = "chrome-extension://ponmlkjihgfedcbaponmlkjihgfedcba"


def _avec_extension(**config) -> TestClient:
    return _client(tailscale_login=LOGIN, origines_extension=f"{FIREFOX}, {CHROME}", **config)


# Avec la permission d'hôte sur l'app, Firefox dit `same-origin` et Chrome `none` (#123).
@pytest.mark.parametrize(("origine", "site"), [(FIREFOX, "same-origin"), (CHROME, "none")])
def test_un_geste_de_l_extension_configuree_est_accepte(origine, site):
    reponse = _post(_avec_extension(), headers={"Origin": origine, "Sec-Fetch-Site": site})

    assert reponse.status_code == 202


@pytest.mark.parametrize(
    ("origine", "site"),
    [
        (AUTRE_FIREFOX, "same-origin"),
        (AUTRE_CHROME, "none"),
        (AUTRE_CHROME, "same-origin"),
        ("https://evil.example.test", "same-origin"),
        ("null", "same-origin"),
        (FIREFOX, "cross-site"),  # sans la permission d'hôte
        (FIREFOX.upper(), "same-origin"),
        (FIREFOX + ".evil.example.test", "same-origin"),
    ],
)
def test_un_geste_d_une_autre_origine_est_refuse(origine, site):
    reponse = _post(_avec_extension(), headers={"Origin": origine, "Sec-Fetch-Site": site})

    assert reponse.status_code == 403


@pytest.mark.parametrize(("origine", "site"), [(FIREFOX, "same-origin"), (CHROME, "none")])
def test_sans_origine_configuree_aucune_extension_n_est_acceptee(origine, site):
    reponse = _post(_strict(), headers={"Origin": origine, "Sec-Fetch-Site": site})

    assert reponse.status_code == 403


def test_l_extension_ne_dispense_pas_de_l_identite():
    reponse = _avec_extension().post(
        "/api/travaux/demo",
        json={"nom": "Persona"},
        headers={"Origin": FIREFOX, "Sec-Fetch-Site": "same-origin"},
    )

    assert reponse.status_code == 403


def test_l_extension_ne_dispense_pas_du_json():
    reponse = _avec_extension().post(
        "/api/travaux/demo",
        data={"nom": "Persona"},
        headers={**AUTH, "Origin": FIREFOX, "Sec-Fetch-Site": "same-origin"},
    )

    assert reponse.status_code == 415


def test_un_geste_de_la_spa_porte_l_origine_de_l_app():
    entetes = {"Origin": ORIGINE_PUBLIQUE, "Sec-Fetch-Site": "same-origin"}

    assert (
        _post(_avec_extension(public_origin=ORIGINE_PUBLIQUE), headers=entetes).status_code == 202
    )


@pytest.mark.parametrize("origine", ["http://testserver", "https://testserver"])
def test_sans_public_origin_same_origin_compare_l_hote(origine):
    """Derrière un proxy TLS, uvicorn voit `http` : `same-origin` atteste déjà du schéma."""
    entetes = {"Origin": origine, "Sec-Fetch-Site": "same-origin"}

    assert _post(_strict(), headers=entetes).status_code == 202


@pytest.mark.parametrize(
    "valeur",
    ["moz-extension://", "moz-extension://*", "https://evil.example.test", FIREFOX + "/x", "*"],
)
def test_une_origine_d_extension_illisible_empeche_le_demarrage(valeur):
    with pytest.raises(ValueError, match="origines_extension"):
        _client(tailscale_login=LOGIN, origines_extension=valeur)


def test_post_daction_sans_corps_passe_le_controle_de_type_mais_pas_le_csrf():
    client = _strict()

    ok = client.post("/api/travaux/inconnu", headers={**AUTH, "Sec-Fetch-Site": "same-origin"})
    cross = client.post("/api/travaux/inconnu", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

    assert ok.status_code == 404  # ni 415 ni 403 : la route n'existe simplement pas
    assert cross.status_code == 403


def test_delete_sans_corps_passe_le_controle_de_type_mais_pas_le_csrf():
    client = _strict()

    ok = client.delete("/api/travaux/demo", headers={**AUTH, "Sec-Fetch-Site": "same-origin"})
    cross = client.delete("/api/travaux/demo", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

    assert ok.status_code == 405
    assert cross.status_code == 403


def test_options_cross_site_est_refuse():
    reponse = _strict().options("/api/offres", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})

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


# Sources de l'identité (amendement de l'ADR 0003) : sur aspire, seule la passerelle du réseau
# du Projet (le port publié, donc `tailscale serve`) peut porter l'en-tête d'identité.
PASSERELLE = "10.144.73.1"


def _depuis(ip: str | None, **config) -> TestClient:
    return TestClient(_creer_app(**config), client=(ip, 50000))


def test_identite_correcte_venue_d_une_autre_source_que_serve_est_refusee():
    client = _depuis(
        "10.144.73.5", auth_mode="tailscale", tailscale_login=LOGIN, sources_identite=PASSERELLE
    )

    assert client.get("/inconnu", headers=AUTH).status_code == 403


def test_identite_correcte_venue_de_la_passerelle_est_acceptee():
    client = _depuis(
        PASSERELLE, auth_mode="tailscale", tailscale_login=LOGIN, sources_identite=PASSERELLE
    )

    assert client.get("/inconnu", headers=AUTH).status_code == 404


def test_une_source_d_identite_illisible_empeche_le_demarrage():
    with pytest.raises(ValueError, match="sources_identite"):
        _depuis(PASSERELLE, tailscale_login=LOGIN, sources_identite="10.144.73.1, passerelle")


SOURCES = {"tailscale_login": LOGIN, "sources_identite": "10.144.73.0/30, fd00::1"}


def test_les_sources_acceptent_des_reseaux():
    assert _depuis("10.144.73.2", **SOURCES).get("/inconnu", headers=AUTH).status_code == 404


def test_healthz_reste_ouvert_a_la_sonde_venue_d_une_autre_source():
    assert _depuis("172.22.0.3", **SOURCES).get("/healthz").status_code == 200


def test_un_pair_inconnu_est_refuse():
    """Sans pair TCP connu (scope `client` absent), rien ne prouve que la requête vient de Serve."""
    assert _depuis(None, **SOURCES).get("/inconnu", headers=AUTH).status_code == 403


def test_une_ipv4_mappee_en_ipv6_est_refusee():
    """uvicorn n'écoute qu'en IPv4 : la passerelle n'arrive jamais sous cette forme. La refuser
    garde l'égalité stricte avec les sources écrites, sans normalisation à justifier."""
    client = _depuis("::ffff:10.144.73.1", **SOURCES)

    assert client.get("/inconnu", headers=AUTH).status_code == 403


def test_un_websocket_venu_d_une_source_non_fiable_est_refuse():
    client = _client_ws(**SOURCES)
    client = TestClient(client.app, client=("10.144.73.9", 50000))
    entetes = {**AUTH, "Sec-Fetch-Site": "same-origin"}

    with (
        pytest.raises(WebSocketDisconnect) as erreur,
        client.websocket_connect("/ws", headers=entetes),
    ):
        pass

    assert erreur.value.code == 1008


def test_un_refus_pour_source_non_fiable_est_journalise_sans_l_en_tete(caplog):
    client = _depuis("10.144.73.9", **SOURCES)

    with caplog.at_level(logging.WARNING):
        client.get("/api/offres", headers=AUTH)

    [ligne] = [r.getMessage() for r in caplog.records if "non fiable" in r.getMessage()]
    assert "10.144.73.9" in ligne and "/api/offres" in ligne
    assert LOGIN not in caplog.text


def test_en_mode_tailscale_sans_sources_d_identite_le_demarrage_est_refuse():
    """Échec fermé : oublier SOURCES_IDENTITE ne laisse jamais n'importe quel pair se dire
    l'utilisateur."""
    with pytest.raises(RuntimeError, match=r"SOURCES_IDENTITE.*\*"):
        _client(auth_mode="tailscale", tailscale_login=LOGIN, sources_identite="")


def test_l_etoile_accepte_toute_source_pour_les_essais_locaux():
    client = _depuis("192.0.2.7", tailscale_login=LOGIN, sources_identite="*")

    assert client.get("/inconnu", headers=AUTH).status_code == 404
