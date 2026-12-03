"""Imprime l'OpenAPI de l'app sur la sortie standard, sans serveur ni base de données.

Source du client TypeScript de la SPA : `npm run gen:api` dans `frontend/`.
"""

import json
import sys

from procrastinate import App
from procrastinate.testing import InMemoryConnector

from assistant_emploi.config import Settings
from assistant_emploi.web.app import create_app


def schema_openapi() -> dict:
    # `InMemoryConnector` : `create_app` exige une file de travaux, et celle de production se
    # connecte à Postgres. Générer le schéma n'a besoin ni de base ni de réseau.
    # Mode `dev` : aucune identité Tailscale ni variable d'environnement n'est requise.
    settings = Settings(_env_file=None, auth_mode="dev")
    return create_app(job_queue=App(connector=InMemoryConnector()), settings=settings).openapi()


if __name__ == "__main__":
    json.dump(schema_openapi(), sys.stdout, indent=2, ensure_ascii=False, sort_keys=True)
    sys.stdout.write("\n")
