def test_healthz_repond_200(client_web):
    response = client_web().get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
