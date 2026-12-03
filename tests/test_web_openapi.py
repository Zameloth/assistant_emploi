import json
import subprocess
import sys


def test_le_module_openapi_imprime_le_schema_sans_serveur_ni_base():
    sortie = subprocess.run(
        [sys.executable, "-m", "assistant_emploi.web.openapi"],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "", "DATABASE_URL": "postgresql+psycopg://inaccessible:0/rien"},
    ).stdout

    schema = json.loads(sortie)

    assert schema["openapi"].startswith("3.")
    assert "/healthz" in schema["paths"]
    assert "/api/offres" in schema["paths"]
