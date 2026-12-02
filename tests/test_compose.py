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
