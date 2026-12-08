"""Déploiement sur aspire par le Catalogue de `self-host` (#73)."""

from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]


def _compose(fichier: str = "compose.yml") -> dict:
    return yaml.safe_load((RACINE / fichier).read_text())


def _labels_de_sauvegarde(compose: dict) -> set[str]:
    return {
        nom
        for nom, definition in (compose.get("volumes") or {}).items()
        if (definition or {}).get("labels", {}).get("self-host.sauvegarde") == "true"
    }


def test_sur_aspire_seul_le_volume_postgres_est_sauvegarde():
    """Le clone vient de GitHub, et le coffre de Bridge ne doit jamais partir sur B2."""
    assert _labels_de_sauvegarde(_compose("compose.aspire.yml")) == {"postgres-data"}
    assert {"postgres-data", "depot-clone", "bridge-data"} <= set(_compose()["volumes"])


def test_en_local_aucun_volume_ne_porte_de_label():
    """Labelliser un volume existant fait proposer à Compose de le recréer, données perdues."""
    assert all(not (v or {}).get("labels") for v in _compose()["volumes"].values())


def test_sur_aspire_web_rejoint_l_observabilite_sous_un_alias_stable():
    """Prometheus et blackbox ne joignent pas l'URL Serve : ils passent par ce réseau (#20)."""
    aspire = _compose("compose.aspire.yml")
    reseaux_de_web = aspire["services"]["web"]["networks"]

    assert aspire["networks"]["observabilite"] == {"external": True}
    assert reseaux_de_web["observabilite"]["aliases"] == ["assistant-emploi-web"]
    assert "default" in reseaux_de_web, "web garde le réseau du Projet (postgres, depot)"


def test_sur_aspire_seul_le_worker_qui_trace_rejoint_langfuse():
    aspire = _compose("compose.aspire.yml")
    services = aspire["services"]

    assert aspire["networks"]["langfuse"] == {"external": True}
    assert set(services["worker"]["networks"]) == {"default", "langfuse"}
    sur_langfuse = {n for n, s in services.items() if "langfuse" in (s.get("networks") or {})}
    assert sur_langfuse == {"worker"}


def test_sur_aspire_les_containers_permanents_redemarrent_apres_un_reboot():
    base = _compose()["services"]
    aspire = _compose("compose.aspire.yml")["services"]

    for nom in ("postgres", "depot", "web", "worker", "bridge"):
        politique = aspire.get(nom, {}).get("restart") or base[nom].get("restart")
        assert politique == "unless-stopped", nom
    assert "restart" not in aspire.get("migrate", {})
