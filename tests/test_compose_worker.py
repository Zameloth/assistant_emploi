from pathlib import Path

import yaml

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
