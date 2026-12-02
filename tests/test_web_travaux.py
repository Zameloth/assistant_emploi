import asyncio
from unittest.mock import Mock

from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector

from assistant_emploi.web.app import create_app
from assistant_emploi.worker.app import NOM_TRAVAIL_DEMO, construire_app


def test_web_met_un_travail_en_file_que_le_worker_execute():
    connector = InMemoryConnector()
    file = construire_app(connector, Mock(), ())
    client = TestClient(create_app(file=file))

    reponse = client.post("/travaux/demo", json={"nom": "Théo"})

    assert reponse.status_code == 202
    assert [j["task_name"] for j in connector.jobs.values()] == [NOM_TRAVAIL_DEMO]
    assert [j["status"] for j in connector.jobs.values()] == ["todo"]

    asyncio.run(file.run_worker_async(wait=False, install_signal_handlers=False))

    assert [j["status"] for j in connector.jobs.values()] == ["succeeded"]
