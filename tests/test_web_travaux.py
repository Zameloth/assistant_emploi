import asyncio
from unittest.mock import Mock

from fastapi.testclient import TestClient
from procrastinate import App
from procrastinate.testing import InMemoryConnector

from assistant_emploi.config import Settings
from assistant_emploi.travaux import NOM_TRAVAIL_DEMO
from assistant_emploi.web.app import create_app
from assistant_emploi.worker.app import construire_app


def test_web_met_un_travail_en_file_que_le_worker_execute():
    connector = InMemoryConnector()
    # web ne connaît pas les tâches du worker : il ne partage que la file et le nom du travail.
    settings = Settings(_env_file=None, auth_mode="dev")
    client = TestClient(
        create_app(job_queue=App(connector=connector), settings=settings),
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    worker = construire_app(connector, Mock(), ())

    reponse = client.post("/travaux/demo", json={"nom": "Théo"})

    assert reponse.status_code == 202
    assert [j["task_name"] for j in connector.jobs.values()] == [NOM_TRAVAIL_DEMO]
    assert [j["status"] for j in connector.jobs.values()] == ["todo"]

    asyncio.run(worker.run_worker_async(wait=False, install_signal_handlers=False))

    assert [j["status"] for j in connector.jobs.values()] == ["succeeded"]
