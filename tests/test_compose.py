from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]


def _services() -> dict:
    return yaml.safe_load((RACINE / "compose.yml").read_text())["services"]


def _commande(service: dict) -> str:
    parties = [service.get("entrypoint", ""), service.get("command", "")]
    return " ".join(" ".join(p) if isinstance(p, list) else str(p) for p in parties)


def test_migrate_ne_tourne_que_sous_son_profil():
    migrate = _services()["migrate"]

    assert migrate["profiles"] == ["migrate"]
    assert "alembic upgrade head" in _commande(migrate)


def test_aucun_service_par_defaut_ne_lance_les_migrations():
    par_defaut = {nom: s for nom, s in _services().items() if not s.get("profiles")}

    assert "web" in par_defaut
    for nom, service in par_defaut.items():
        assert "alembic" not in _commande(service), nom
        assert "migrate" not in service.get("depends_on", {}), nom


def test_compose_ne_fixe_jamais_auth_mode_dev():
    aspire = yaml.safe_load((RACINE / "compose.aspire.yml").read_text())["services"]
    services = [*_services().items(), *aspire.items()]

    for nom, service in services:
        env = service.get("environment") or {}
        env = dict(e.split("=", 1) for e in env) if isinstance(env, list) else env
        valeur = str(env.get("AUTH_MODE", ""))
        # Ni en dur, ni comme valeur par défaut d'une interpolation `${AUTH_MODE:-dev}`.
        assert "dev" not in valeur, nom


def test_web_recoit_le_mode_dauth_le_login_et_lorigine_publique():
    env = _services()["web"]["environment"]

    assert env["AUTH_MODE"] == "${AUTH_MODE:-tailscale}"
    assert "TAILSCALE_LOGIN" in env
    assert "PUBLIC_ORIGIN" in env
    assert env["ORIGINES_EXTENSION"] == "${ORIGINES_EXTENSION:-}"
    assert "DATABASE_URL" in env


def test_worker_et_migrate_ne_recoivent_aucune_variable_dauth():
    for nom in ("worker", "migrate"):
        env = _services()[nom]["environment"]

        assert not {"AUTH_MODE", "TAILSCALE_LOGIN", "PUBLIC_ORIGIN", "ORIGINES_EXTENSION"} & set(
            env
        ), nom
        assert "DATABASE_URL" in env


def test_env_example_ne_fixe_jamais_auth_mode_dev_actif():
    lignes = (RACINE / ".env.example").read_text().splitlines()
    actives = [ligne.strip() for ligne in lignes if ligne.strip().startswith("AUTH_MODE")]

    assert actives == ["AUTH_MODE="]


def test_port_de_web_publie_sur_127_0_0_1_seulement():
    ports = _services()["web"]["ports"]

    assert ports
    for port in ports:
        assert str(port).startswith("127.0.0.1:"), port


def test_web_recoit_les_sources_d_identite_sans_valeur_par_defaut():
    """Sans valeur, web refuse de démarrer en mode tailscale : rien n'ouvre la porte en silence."""
    assert _services()["web"]["environment"]["SOURCES_IDENTITE"] == "${SOURCES_IDENTITE:-}"


def test_env_example_accepte_toute_source_pour_le_local_seulement():
    lignes = (RACINE / ".env.example").read_text().splitlines()

    assert [ligne for ligne in lignes if ligne.startswith("SOURCES_IDENTITE")] == [
        "SOURCES_IDENTITE=*"
    ]
