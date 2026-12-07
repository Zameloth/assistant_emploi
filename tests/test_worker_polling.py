"""La tâche planifiée `polling_entreprises_cibles` : ses créneaux de 2 h, de 8 h à 20 h, et la
mise en file de l'Adéquation des seules nouvelles Offres.

Le seam est la tâche de `TACHES_PLANIFIEES`, exécutée par le worker sur une file en mémoire ; le
Dépôt emploi est le factice, l'ATS rejoue des réponses enregistrées, l'horloge est réglable.
"""

import asyncio
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from croniter import croniter
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.db import get_engine
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.travaux import NOM_TRAVAIL_ADEQUATION
from assistant_emploi.worker import processus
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
    """Le worker sur un Dépôt factice qui suit Exemple Robotique (Greenhouse), à 10 h ; son
    board a déjà été lu une fois, vide (le premier passage n'envoie que les Offres récentes)."""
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
    vide = ClientEnregistre({GH: Reponse(200, {"jobs": []})})
    poller_entreprises_cibles(depot, engine, vide, horloge)
    monkeypatch.setattr(processus, "depot_du_processus", lambda: depot)
    monkeypatch.setattr(processus, "client_ats_du_processus", lambda: client)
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


def test_la_tache_met_en_file_l_adequation_des_nouvelles_offres(engine, board):
    heartbeats, connector = _passer_la_tache(engine, board)

    assert len(_adequations_en_file(connector)) == 2  # la troisième est aux États-Unis
    assert heartbeats.derniere_reussite("polling_entreprises_cibles") == board.maintenant()


def test_les_offres_du_polling_restees_sans_adequation_sont_remises_en_file(engine, board):
    # Un polling interrompu (délai dépassé, worker tué) a commité ces Offres sans les mettre en
    # file : elles ne sont plus « nouvelles », la tâche suivante les reprend (pas celles que le
    # polling a écartées du Pré-tri).
    resultat = poller_entreprises_cibles(
        processus.depot_du_processus(), engine, processus.client_ats_du_processus(), board
    )
    board.avancer(timedelta(hours=2))

    _, connector = _passer_la_tache(engine, board)

    assert len(resultat.nouvelles) == 3
    assert _adequations_en_file(connector) == sorted(resultat.en_file)


def test_une_offre_du_golden_set_n_est_pas_remise_en_file(engine, board):
    # Une Offre importée pour le golden set reste sans Adéquation exprès (labellisation à
    # l'aveugle) : même si son lien pointe vers le board d'une Entreprise cible, la reprise ne
    # doit pas l'évaluer, sinon son score apparaîtrait dans le Tri.
    nouvelles = poller_entreprises_cibles(
        processus.depot_du_processus(), engine, processus.client_ats_du_processus(), board
    ).nouvelles
    with Session(engine) as session, session.begin():
        session.add(
            OffreGolden(
                offre_id=nouvelles[0],
                id_golden="exemple_golden",
                ajoutee_le=datetime(2026, 12, 7, 9, tzinfo=UTC),
            )
        )

    _, connector = _passer_la_tache(engine, board)

    assert nouvelles[0] not in _adequations_en_file(connector)


def test_les_offres_deja_evaluees_ne_sont_pas_remises_en_file(engine, board):
    nouvelles = poller_entreprises_cibles(
        processus.depot_du_processus(), engine, processus.client_ats_du_processus(), board
    ).nouvelles
    with Session(engine) as session, session.begin():
        for offre_id in nouvelles:
            session.add(
                Adequation(
                    offre_id=offre_id,
                    evaluee_le=datetime(2026, 12, 7, 9, tzinfo=UTC),
                    etape="pre_tri_fait",
                    version_prompt_pre_tri="pre_tri.v1",
                    modele_pre_tri="factice",
                    estimation=50,
                    champs={"titre": "Ingénieur"},
                    eliminations=[],
                    alerte_immediate=False,
                )
            )

    _, connector = _passer_la_tache(engine, board)

    assert _adequations_en_file(connector) == []


def test_la_tache_declare_disparue_une_offre_apres_le_nombre_de_releves_regle(
    engine, board, monkeypatch
):
    monkeypatch.setenv("LECTURES_AVANT_DISPARITION", "1")
    _passer_la_tache(engine, board)
    corps = json.loads((FIXTURES / "greenhouse_board.json").read_text(encoding="utf-8"))
    corps["jobs"] = corps["jobs"][:2]
    monkeypatch.setattr(
        processus, "client_ats_du_processus", lambda: ClientEnregistre({GH: Reponse(200, corps)})
    )
    board.avancer(timedelta(hours=2))

    _passer_la_tache(engine, board)

    with Session(engine) as session:
        disparues = session.scalars(
            select(OffreCanonique.cle_ats).where(OffreCanonique.disparue_le.is_not(None))
        ).all()
    assert disparues == ["greenhouse:exemple-robotique:7217924665"]
