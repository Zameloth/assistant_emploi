import re
from datetime import time
from pathlib import Path

import yaml

from assistant_emploi.config import Settings
from assistant_emploi.llm import SocleLLM

RACINE = Path(__file__).resolve().parents[1]


def _services() -> dict:
    return yaml.safe_load((RACINE / "compose.yml").read_text())["services"]


def test_le_worker_demarre_par_defaut_apres_postgres_sans_migrer():
    worker = _services()["worker"]

    assert not worker.get("profiles")
    assert worker["command"] == ["python", "-m", "assistant_emploi.worker"]
    assert worker["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert "migrate" not in worker["depends_on"]
    assert "DATABASE_URL" in worker["environment"]


def _resoudre(valeur: str, environnement: dict[str, str]) -> str:
    """Substitue `${NOM:-defaut}` et `${NOM}` comme compose, depuis `environnement`."""

    def remplacer(m: re.Match) -> str:
        return environnement.get(m["nom"]) or (m["defaut"] or "")

    return re.sub(r"\$\{(?P<nom>[A-Z_]+)(?::-(?P<defaut>[^}]*))?\}", remplacer, valeur)


VARIABLES_DU_SOCLE = {
    "LLM_MODE",
    "LLM_CASSETTES",
    "LLM_MODELE_TRIAGE",
    "LLM_MODELE_REDACTION",
    "LLM_ETAGE_ADEQUATION",
    "LLM_EFFORT_TRIAGE",
    "LLM_EFFORT_REDACTION",
    "LLM_EFFORT_ADEQUATION",
    "LLM_FOURNISSEURS_TRIAGE",
    "LLM_FOURNISSEURS_REDACTION",
    "LLM_FOURNISSEURS_REPLI",
    "OPENROUTER_API_KEY",
    "LANGFUSE_BASE_URL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
}


def test_le_worker_recoit_de_l_environnement_ce_qu_il_faut_pour_construire_le_socle_llm(engine):
    environnement = _services()["worker"]["environment"]

    assert set(environnement) >= VARIABLES_DU_SOCLE
    for nom in VARIABLES_DU_SOCLE:
        # Aucune valeur écrite en dur : tout vient de l'environnement de l'hôte.
        assert str(environnement[nom]).startswith(f"${{{nom}"), nom

    hote = {"LLM_MODE": "reel", "OPENROUTER_API_KEY": "cle-factice"}
    reglages = Settings(
        _env_file=None,
        **{
            nom.lower(): _resoudre(str(environnement[nom]), hote)
            for nom in VARIABLES_DU_SOCLE
            if _resoudre(str(environnement[nom]), hote)
        },
    )
    assert reglages.llm_mode == "reel"
    assert reglages.openrouter_api_key.get_secret_value() == "cle-factice"
    assert reglages.llm_etage_adequation == "redaction"
    SocleLLM.depuis_reglages(reglages, engine, pseudonymes=None)  # ne lève pas


def test_un_effort_d_adequation_vide_dans_l_environnement_vaut_none(monkeypatch):
    # Le conteneur écrit `LLM_EFFORT_ADEQUATION=` (compose `${...:-}`) : une chaîne vide.
    monkeypatch.setenv("LLM_EFFORT_ADEQUATION", "")

    assert Settings(_env_file=None).llm_effort_adequation is None

    monkeypatch.setenv("LLM_EFFORT_ADEQUATION", "high")
    assert Settings(_env_file=None).llm_effort_adequation == "high"


def test_le_worker_recoit_les_cles_vapid_pour_annoncer_les_dossiers_prets():
    """Sans elles, `depuis_reglages` rend None et aucune notification ne part du worker."""
    services = _services()

    for nom in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUJET"):
        assert services["worker"]["environment"][nom] == services["web"]["environment"][nom], nom


def test_le_worker_recoit_l_heure_du_digest_et_la_lit_comme_une_heure():
    brute = str(_services()["worker"]["environment"]["DIGEST_HEURE"])

    reglages = Settings(_env_file=None, digest_heure=_resoudre(brute, {}))

    assert reglages.digest_heure == time(8, 0)
    assert Settings(
        _env_file=None, digest_heure=_resoudre(brute, {"DIGEST_HEURE": "07:30"})
    ).digest_heure == time(7, 30)
