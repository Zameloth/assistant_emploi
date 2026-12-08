"""La tâche planifiée « devoilement_des_labels » : le Dépôt l'emporte (ADR 0001). Une Offre
d'alerte dont le fichier de Label existe dans le Dépôt emploi n'est plus à l'aveugle, et son
Adéquation est remise en file (l'Entreprise cible différée sera ajoutée)."""

import asyncio
from datetime import date, datetime

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector

from assistant_emploi.db import get_engine
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Label, OffreLabellisee
from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.worker import processus
from assistant_emploi.worker.planification import TACHES_PLANIFIEES


@pytest.fixture
def depot(engine, persona, tmp_path, monkeypatch):
    depot = depot_factice(persona, tmp_path / "depot")
    monkeypatch.setattr(processus, "depot_du_processus", lambda: depot)
    monkeypatch.setattr(
        processus,
        "horloge_du_processus",
        lambda: HorlogeReglable(datetime(2026, 12, 7, 11, tzinfo=PARIS)),
    )
    get_engine.cache_clear()
    yield depot
    get_engine.cache_clear()


def _passer_la_tache() -> InMemoryConnector:
    connector = InMemoryConnector()
    file = App(connector=connector)
    tache = next(t for t in TACHES_PLANIFIEES if t.nom == "devoilement_des_labels")

    async def scenario():
        async with file.open_async():
            await tache.executer(file)

    asyncio.run(scenario())
    return connector


def _ecrire_le_label(depot, offre_id: int) -> None:
    depot.ecrire_offre_labellisee(
        OffreLabellisee(
            id=f"alerte_{offre_id}",
            intitule="Ingénieur data",
            entreprise="Pixelia",
            lieu="Paris",
            source="Welcome to the Jungle",
            url=None,
            label=Label(valeur="go", motif=None, note=None, donne_le=date(2026, 12, 2)),
            texte="Nous cherchons un ingénieur data.",
        )
    )


def test_une_offre_dont_le_fichier_de_label_existe_est_devoilee_et_son_adequation_remise_en_file(
    engine, depot, evaluer, a_l_aveugle, session
):
    offre = a_l_aveugle(evaluer("Pixelia"))
    _ecrire_le_label(depot, offre)  # poussé à la main, ou base restaurée

    connector = _passer_la_tache()

    assert not est_a_l_aveugle(session, offre)
    assert [(j["task_name"], j["args"]) for j in connector.jobs.values()] == [
        ("adequation.evaluer", {"offre_id": offre})
    ]


def test_une_offre_sans_fichier_de_label_reste_a_l_aveugle_et_rien_n_est_mis_en_file(
    engine, depot, evaluer, a_l_aveugle, session
):
    offre = a_l_aveugle(evaluer("Pixelia"))

    connector = _passer_la_tache()

    assert est_a_l_aveugle(session, offre)
    assert not connector.jobs
