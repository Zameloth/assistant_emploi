"""La tâche planifiée `polling_entreprises_cibles` : ses créneaux de 2 h, de 8 h à 20 h, et la
mise en file de l'Adéquation des seules nouvelles Offres.

Le seam est la tâche de `TACHES_PLANIFIEES`, exécutée par le worker sur une file en mémoire ; le
Dépôt emploi est le factice, l'ATS rejoue des réponses enregistrées, l'horloge est réglable.
"""

import asyncio
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from croniter import croniter
from procrastinate import App
from procrastinate.testing import InMemoryConnector

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.db import get_engine
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.travaux import NOM_TRAVAIL_ADEQUATION
from assistant_emploi.worker import planification, processus
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
FIXTURES = RACINE / "tests" / "fixtures" / "ats"
GH = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs?content=true"
TACHE = next(t for t in TACHES_PLANIFIEES if t.nom == "polling_entreprises_cibles")


def _creneaux(horloge: HorlogeReglable, jusqu_a: timedelta) -> list[str]:
    """Les déclenchements du cron depuis l'instant de l'horloge, en heure de Paris."""
    debut = horloge.maintenant()
    iterateur = croniter(TACHE.cron, debut)
    instants = []
    while (instant := iterateur.get_next(datetime)) < debut + jusqu_a:
        instants.append(instant.astimezone(PARIS).strftime("%d %H:%M"))
    return instants


def test_le_polling_passe_toutes_les_2_heures_de_8h_a_20h():
    horloge = HorlogeReglable(datetime(2026, 12, 7, 6, 30, tzinfo=PARIS))

    assert _creneaux(horloge, timedelta(days=1)) == [
        "07 08:00",
        "07 10:00",
        "07 12:00",
        "07 14:00",
        "07 16:00",
        "07 18:00",
        "07 20:00",
    ]
    horloge.regler(datetime(2026, 12, 7, 20, 1, tzinfo=PARIS))
    assert _creneaux(horloge, timedelta(hours=13)) == ["08 08:00"]  # rien la nuit


@pytest.fixture
def board(engine, tmp_path, monkeypatch):
    """Le worker sur un Dépôt factice qui suit Exemple Robotique (Greenhouse), à 10 h."""
    persona = shutil.copytree(PERSONA, tmp_path / "persona")
    (persona / "entreprises_cibles.yaml").write_text(
        "- nom: Exemple Robotique\n  acces:\n    type: ats\n    ats: greenhouse\n"
        "    slug: exemple-robotique\n  ajout: manuel\n",
        encoding="utf-8",
    )
    depot = depot_factice(persona, tmp_path / "depot")
    corps = json.loads((FIXTURES / "greenhouse_board.json").read_text(encoding="utf-8"))
    client = ClientEnregistre({GH: Reponse(200, corps)})
    horloge = HorlogeReglable(datetime(2026, 12, 7, 10, 0, tzinfo=PARIS))
    monkeypatch.setattr(planification, "_depot", lambda: depot)
    monkeypatch.setattr(planification, "_client_ats", lambda: client)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: horloge)
    get_engine.cache_clear()
    yield horloge
    get_engine.cache_clear()


def _passer_la_tache(engine, horloge):
    connector = InMemoryConnector()
    heartbeats = Heartbeats(engine, horloge)
    app = construire_app(connector, heartbeats, (TACHE,))

    async def scenario():
        async with App(connector=connector).open_async():
            await app.configure_task(name=f"planifiee.{TACHE.nom}").defer_async(timestamp=0)
        await app.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return heartbeats, connector


def _adequations_en_file(connector) -> list[int]:
    return sorted(
        j["args"]["offre_id"]
        for j in connector.jobs.values()
        if j["task_name"] == NOM_TRAVAIL_ADEQUATION
    )


def test_la_tache_met_en_file_l_adequation_des_nouvelles_offres_seulement(engine, board):
    heartbeats, connector = _passer_la_tache(engine, board)

    assert len(_adequations_en_file(connector)) == 3
    assert heartbeats.derniere_reussite("polling_entreprises_cibles") == board.maintenant()

    board.avancer(timedelta(hours=2))
    _, connector = _passer_la_tache(engine, board)

    assert _adequations_en_file(connector) == []
