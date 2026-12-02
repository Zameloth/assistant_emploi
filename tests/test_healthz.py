from fastapi.testclient import TestClient

from assistant_emploi.config import Settings
from assistant_emploi.web.app import create_app


def test_healthz_repond_200():
    client = TestClient(create_app(settings=Settings(_env_file=None, auth_mode="dev")))

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
