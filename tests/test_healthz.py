from fastapi.testclient import TestClient

from assistant_emploi.web.app import create_app


def test_healthz_repond_200():
    client = TestClient(create_app())

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
