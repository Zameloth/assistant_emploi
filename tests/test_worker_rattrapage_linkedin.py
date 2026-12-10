"""La tâche planifiée `rattrapage_linkedin` (#106) : la nuit, lit la page des Offres d'alerte
LinkedIn évaluées sans texte et remet en file la réévaluation de celles qui l'ont obtenu.

Le seam est la tâche de `TACHES_PLANIFIEES` (et `tache_rattrapage_linkedin`), exécutée par le
worker sur une file en mémoire ; les pages LinkedIn sont factices, aucune requête réelle.
"""

import asyncio
import logging
from datetime import datetime, time, timedelta

import pytest
from croniter import croniter
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

# Les fabriques de l'Offre d'alerte LinkedIn et des pages factices sont celles de la commande.
from test_collecte_alertes_rattrapage_texte import PagesFactices, _golden, _offre

from assistant_emploi.collecte.linkedin_texte import LectureLinkedInRefusee
from assistant_emploi.collecte.models import Apparition
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.travaux import NOM_TRAVAIL_ADEQUATION, NOM_TRAVAIL_ALERTE_IMMEDIATE
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import (
    TACHES_PLANIFIEES,
    FenetreDeSauvegardeError,
    tache_rattrapage_linkedin,
)

LE_10_DECEMBRE = HorlogeReglable(datetime(2026, 12, 10, 2, 15, 20, tzinfo=PARIS))


def _declenchements(cron: str, jour: datetime):
    iterateur = croniter(cron, jour - timedelta(seconds=1))
    while (instant := iterateur.get_next(datetime)) < jour + timedelta(days=1):
        yield instant.astimezone(PARIS)


def test_le_rattrapage_linkedin_est_planifie_a_2h15_par_defaut():
    [tache] = [t for t in TACHES_PLANIFIEES if t.nom == "rattrapage_linkedin"]

    [instant] = _declenchements(tache.cron, datetime(2026, 12, 10, tzinfo=PARIS))

    assert instant.time() == time(2, 15)
    assert Settings(_env_file=None).linkedin_rattrapage_cron == "15 2 * * *"


def test_le_cron_du_rattrapage_est_reglable_et_refuse_dans_la_fenetre_de_sauvegarde():
    tache = tache_rattrapage_linkedin(
        Settings(_env_file=None, linkedin_rattrapage_cron="30 1 * * *")
    )
    assert tache.cron == "30 1 * * *"

    with pytest.raises(FenetreDeSauvegardeError):
        tache_rattrapage_linkedin(Settings(_env_file=None, linkedin_rattrapage_cron="0 4 * * *"))


def test_le_delai_max_couvre_le_plafond_de_lectures_au_delai_entre_deux_requetes():
    reglages = Settings(
        _env_file=None, linkedin_rattrapage_plafond=30, linkedin_delai_lectures=30.0
    )

    tache = tache_rattrapage_linkedin(reglages)

    # 30 lectures x 30 s, doublées pour le repli sur /jobs/view, plus une marge.
    assert tache.delai_max >= 30 * 30 * 2
    assert tache.delai_max <= 3600


class PipelineSansTravail:
    """Le pipeline d'Adéquation factice : les réévaluations mises en file ne coûtent rien."""

    async def evaluer(self, offre_id: int, reevaluer: bool = False):
        return None


@pytest.fixture
def worker(engine, monkeypatch):
    """Le processus du worker : horloge réglée, base de test, pages LinkedIn factices."""
    pages = PagesFactices()
    reglages = {"linkedin_delai_lectures": 0.0}
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: LE_10_DECEMBRE)
    monkeypatch.setattr(processus, "pages_linkedin_du_processus", lambda: pages)
    for nom, valeur in reglages.items():
        monkeypatch.setenv(nom.upper(), str(valeur))
    monkeypatch.setenv("LINKEDIN_LECTURE", "true")
    get_engine.cache_clear()
    yield pages
    get_engine.cache_clear()


def _passer_la_tache(engine):
    connector = InMemoryConnector()
    heartbeats = Heartbeats(engine, LE_10_DECEMBRE)
    tache = tache_rattrapage_linkedin(Settings(_env_file=None))
    app = construire_app(
        connector, heartbeats, (tache,), pipeline_adequation=lambda: PipelineSansTravail()
    )

    async def scenario():
        async with App(connector=connector).open_async():
            await app.configure_task(name=f"planifiee.{tache.nom}").defer_async(timestamp=0)
        await app.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return heartbeats, connector


def _reevaluations(connector) -> list[int]:
    return [
        j["args"]["offre_id"]
        for j in connector.jobs.values()
        if j["task_name"] == NOM_TRAVAIL_ADEQUATION and j["args"].get("reevaluer")
    ]


def test_la_tache_lit_le_texte_remet_la_reevaluation_en_file_et_ecrit_son_heartbeat(engine, worker):
    offre_id = _offre(engine, 1)

    heartbeats, connector = _passer_la_tache(engine)

    assert worker.urls == ["https://www.linkedin.com/comm/jobs/view/4000000001/"]
    with Session(engine) as session:
        assert session.scalars(select(Apparition.texte)).one() == "Le texte lu sur la page."
    assert offre_id in _reevaluations(connector)
    assert heartbeats.derniere_reussite("rattrapage_linkedin") == LE_10_DECEMBRE.maintenant()


def test_interrupteur_coupe_aucune_requete_la_tache_le_dit_et_reussit(
    engine, worker, monkeypatch, caplog
):
    monkeypatch.setenv("LINKEDIN_LECTURE", "false")
    _offre(engine, 1)

    with caplog.at_level(logging.INFO):
        heartbeats, connector = _passer_la_tache(engine)

    assert worker.urls == []
    assert _reevaluations(connector) == []
    assert "lecture coupée" in caplog.text
    assert heartbeats.derniere_reussite("rattrapage_linkedin") == LE_10_DECEMBRE.maintenant()


def test_la_tache_s_arrete_au_plafond_d_offres_par_passage_et_reprend_le_reste_ensuite(
    engine, worker, monkeypatch
):
    monkeypatch.setenv("LINKEDIN_RATTRAPAGE_PLAFOND", "2")
    ids = [_offre(engine, numero) for numero in (1, 2, 3)]

    _, premier = _passer_la_tache(engine)
    assert len(worker.urls) == 2
    assert _reevaluations(premier) == ids[:2]

    worker.urls.clear()
    _, second = _passer_la_tache(engine)
    # Le pipeline factice n'enregistre pas d'Adéquation : les deux premières sont remises en file
    # sans relecture, la troisième est lue.
    assert [u[-11:] for u in worker.urls] == ["4000000003/"]
    assert ids[2] in _reevaluations(second)


def test_la_tache_s_arrete_apres_cinq_refus_passagers_d_affilee_et_reussit_quand_meme(
    engine, worker, caplog
):
    refus = LectureLinkedInRefusee("429", definitif=False)
    worker.refus = {f"{numero:02d}/": refus for numero in range(1, 9)}
    for numero in range(1, 9):
        _offre(engine, numero)

    with caplog.at_level(logging.INFO):
        heartbeats, connector = _passer_la_tache(engine)

    assert len(worker.urls) == 5
    assert _reevaluations(connector) == []
    assert "lues=0 refus_passagers=5 refus_definitifs=0 remises_en_file=0" in caplog.text
    assert "arret=oui restantes=8" in caplog.text
    assert heartbeats.derniere_reussite("rattrapage_linkedin") == LE_10_DECEMBRE.maintenant()


def test_le_bilan_est_journalise_avec_lues_refus_et_remises_en_file(engine, worker, caplog):
    worker.refus = {
        "02/": LectureLinkedInRefusee("429", definitif=False),
        "03/": LectureLinkedInRefusee("404", definitif=True),
    }
    for numero in (1, 2, 3):
        _offre(engine, numero)

    with caplog.at_level(logging.INFO):
        _passer_la_tache(engine)

    assert "lues=1 refus_passagers=1 refus_definitifs=1 remises_en_file=1" in caplog.text


def test_une_offre_a_l_aveugle_n_est_ni_devoilee_ni_notifiee(engine, worker):
    a_l_aveugle = _offre(engine, 1)
    _golden(engine, a_l_aveugle, origine="alerte")

    _, connector = _passer_la_tache(engine)

    assert _reevaluations(connector) == [a_l_aveugle]
    assert NOM_TRAVAIL_ALERTE_IMMEDIATE not in [j["task_name"] for j in connector.jobs.values()]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).where(OffreGolden.devoilee_le.is_not(None))) == 0
