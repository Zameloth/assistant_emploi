"""Le travail d'Adéquation ajoute aux Entreprises cibles l'entreprise d'une Offre qui passe le
Pré-tri et dont le lien révèle un ATS supporté ; une panne du service Dépôt n'y fait pas échouer
l'Adéquation.

Tout passe par un vrai worker procrastinate sur une file en mémoire, vers le Dépôt factice."""

import asyncio
from datetime import datetime
from unittest.mock import Mock

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import AdequationLue, derniere_adequation
from assistant_emploi.db import get_engine
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.golden_set import devoiler
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.travaux import mettre_en_file_adequation
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app

URL_ORME = "https://job-boards.greenhouse.io/ormeconseil/jobs/4012345678"


class PipelineDejaFait:
    """L'Adéquation est déjà enregistrée en base : le travail n'appelle aucun LLM."""

    def __init__(self, engine) -> None:
        self._engine = engine

    async def evaluer(self, offre_id: int) -> AdequationLue:
        with Session(self._engine) as session:
            adequation = derniere_adequation(session, offre_id)
        assert adequation is not None
        return adequation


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


def _evaluer_dans_le_worker(engine, offre_id: int) -> dict[str, str]:
    connector = InMemoryConnector()
    file = App(connector=connector)
    worker = construire_app(
        connector, Mock(), (), pipeline_adequation=lambda: PipelineDejaFait(engine)
    )

    async def scenario():
        async with file.open_async():
            await mettre_en_file_adequation(file, offre_id)
        await worker.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return {j["task_name"]: j["status"] for j in connector.jobs.values()}


def test_l_adequation_d_une_offre_d_un_ats_supporte_ajoute_son_entreprise(engine, evaluer, depot):
    offre = evaluer("Orme Conseil", url=URL_ORME)

    assert _evaluer_dans_le_worker(engine, offre) == {"adequation.evaluer": "succeeded"}

    assert depot.entreprises_cibles()[-1].nom == "Orme Conseil"


def test_l_entreprise_d_une_offre_a_l_aveugle_n_est_ajoutee_qu_apres_son_label(
    engine, evaluer, a_l_aveugle, depot
):
    offre = a_l_aveugle(evaluer("Orme Conseil", url=URL_ORME))
    avant = [e.nom for e in depot.entreprises_cibles()]

    _evaluer_dans_le_worker(engine, offre)
    assert [e.nom for e in depot.entreprises_cibles()] == avant  # rien qui trahisse le Pré-tri

    with Session(engine) as session, session.begin():
        devoiler(session, offre, HorlogeReglable(datetime(2026, 12, 7, 11, tzinfo=PARIS)))
    _evaluer_dans_le_worker(engine, offre)

    assert depot.entreprises_cibles()[-1].nom == "Orme Conseil"


def test_le_rattrapage_du_polling_saute_le_golden_set_des_candidatures_pas_les_offres_d_alerte(
    engine,
):
    from datetime import UTC

    from assistant_emploi.collecte.models import EtatEntrepriseCible
    from assistant_emploi.collecte.service import enregistrer_offre
    from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
    from assistant_emploi.worker.entreprises_cibles import offres_du_polling_sans_adequation

    maintenant = datetime(2026, 12, 7, 11, tzinfo=PARIS)
    ids = {}
    with Session(engine) as session, session.begin():
        session.add(
            EtatEntrepriseCible(
                cle="greenhouse:ormeconseil",
                nom="Orme Conseil",
                ats="greenhouse",
                slug="ormeconseil",
                suivie_depuis=maintenant.astimezone(UTC),
            )
        )
        for nom, origine in (("annonce", "candidature"), ("alerte", "alerte"), ("libre", None)):
            ids[nom] = enregistrer_offre(
                session,
                vue_le=maintenant,
                entreprise="Orme Conseil",
                titre=f"Ingénieur {nom}",
                cle_ats=f"greenhouse:ormeconseil:{nom}",
            ).offre.id
            if origine:
                ajouter_a_labelliser(
                    session, ids[nom], nom, HorlogeReglable(maintenant), origine=origine
                )

    assert offres_du_polling_sans_adequation(engine) == [ids["alerte"], ids["libre"]]


def test_une_panne_du_service_depot_ne_fait_pas_echouer_l_adequation(
    engine, evaluer, depot, monkeypatch
):
    def en_panne(_entreprise):
        raise OSError("service Dépôt injoignable")

    monkeypatch.setattr(depot, "ajouter_entreprise_cible", en_panne)
    offre = evaluer("Orme Conseil", url=URL_ORME)

    assert _evaluer_dans_le_worker(engine, offre) == {"adequation.evaluer": "succeeded"}
