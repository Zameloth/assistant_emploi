"""Déploiement sur aspire par le Catalogue de `self-host` (#73)."""

import ipaddress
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


def test_sur_aspire_web_rejoint_le_seul_reseau_des_sondes_sous_un_alias_stable():
    """Blackbox ne joint pas l'URL Serve : il passe par ce réseau, et rien d'autre de l'infra."""
    aspire = _compose("compose.aspire.yml")
    reseaux_de_web = aspire["services"]["web"]["networks"]

    assert aspire["networks"]["sondes-projets"] == {"external": True}
    assert "observabilite" not in aspire["networks"]
    assert set(reseaux_de_web) == {"default", "sondes-projets"}
    assert reseaux_de_web["sondes-projets"]["aliases"] == ["assistant-emploi-web"]


def test_sur_aspire_l_identite_n_est_crue_que_de_la_passerelle_du_reseau_du_projet():
    """Le port publié, que sert `tailscale serve`, arrive par la passerelle de `default` : un
    container (du Projet ou des sondes) arrive avec sa propre IP et ne peut pas forger l'en-tête.
    La valeur est écrite ici, pas dans le .env : on ne peut pas l'oublier sur aspire."""
    aspire = _compose("compose.aspire.yml")
    [plage] = aspire["networks"]["default"]["ipam"]["config"]
    reseau = ipaddress.ip_network(plage["subnet"])
    web = aspire["services"]["web"]

    assert not reseau.overlaps(ipaddress.ip_network("172.16.0.0/12")), "pools Docker par défaut"
    assert not reseau.overlaps(ipaddress.ip_network("192.168.0.0/16")), "pools Docker, box"
    assert web["environment"]["SOURCES_IDENTITE"] == str(next(reseau.hosts()))
    # Les ports publiés passent par ce réseau, quel que soit l'ordre des noms des réseaux.
    assert web["networks"]["default"]["gw_priority"] > 0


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


def test_web_ne_croit_jamais_x_forwarded_for():
    """L'IP du pair TCP fait foi pour SOURCES_IDENTITE : uvicorn ne la réécrit d'aucun en-tête."""
    web = _compose()["services"]["web"]
    cmd = next(
        ligne
        for ligne in (RACINE / "Dockerfile").read_text().splitlines()
        if ligne.startswith("CMD") and "uvicorn" in ligne
    )

    assert (
        "command" not in web and "command" not in _compose("compose.aspire.yml")["services"]["web"]
    )
    assert '"--no-proxy-headers"' in cmd


def test_sur_aspire_aucun_container_ne_peut_usurper_la_passerelle():
    """Pas de raw sockets (ARP spoofing de la passerelle) ni d'élévation par setuid."""
    aspire = _compose("compose.aspire.yml")["services"]

    for nom in ("postgres", "depot", "bridge", "web", "worker"):
        assert "NET_RAW" in aspire[nom]["cap_drop"], nom
        assert "no-new-privileges:true" in aspire[nom]["security_opt"], nom
