"""La tâche planifiée `rattrapage_linkedin` (#106) : la nuit, lit la page des Offres d'alerte
LinkedIn évaluées sans texte et remet en file la réévaluation de celles qui l'ont obtenu.

Le seam est la tâche de `TACHES_PLANIFIEES` (et `tache_rattrapage_linkedin`), exécutée par le
worker sur une file en mémoire ; les pages LinkedIn sont factices, aucune requête réelle.
"""

import asyncio
import logging
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from croniter import croniter
from procrastinate import App
from procrastinate.testing import InMemoryConnector

# Les fabriques de l'Offre d'alerte LinkedIn et des pages factices sont celles de la commande.
from rattrapage_texte_support import PagesFactices, au_golden_set, offre_d_alerte
from sqlalchemy import func, select
from sqlalchemy.orm import Session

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
    verifier_hors_fenetre_de_sauvegarde,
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

    # 30 lectures, doublées pour le repli sur /jobs/view, de 30 s de délai et 10 s d'attente HTTP
    # au plus chacune, plus une marge.
    assert tache.delai_max >= 30 * 2 * (30 + 10)
    assert tache.delai_max <= 3600


def test_un_cron_dont_le_passage_deborde_sur_la_sauvegarde_est_refuse():
    tache_rattrapage_linkedin(Settings(_env_file=None, linkedin_rattrapage_cron="15 2 * * *"))

    with pytest.raises(FenetreDeSauvegardeError):  # 3 h 30 + 45 min de passage : jusqu'à 4 h 15
        tache_rattrapage_linkedin(Settings(_env_file=None, linkedin_rattrapage_cron="30 3 * * *"))


class PipelineAlertant:
    """Le pipeline d'Adéquation factice, sans LLM : toute Adéquation qu'il rend appellerait une
    Alerte immédiate, si le travail ne reconnaissait pas la réévaluation."""

    def __init__(self) -> None:
        self.appels: list[tuple[int, bool]] = []

    async def evaluer(self, offre_id: int, reevaluer: bool = False):
        self.appels.append((offre_id, reevaluer))
        return SimpleNamespace(alerte_immediate=True)


@pytest.fixture
def pages(engine, monkeypatch):
    """Les pages LinkedIn factices du processus du worker, l'horloge réglée, la base de test."""
    pages = PagesFactices()
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: LE_10_DECEMBRE)
    monkeypatch.setattr(processus, "pages_linkedin_du_processus", lambda: pages)
    monkeypatch.setenv("LINKEDIN_DELAI_LECTURES", "0")
    monkeypatch.setenv("LINKEDIN_LECTURE", "true")
    get_engine.cache_clear()
    yield pages
    get_engine.cache_clear()


def _passer_la_tache(engine, pipeline=None):
    connector = InMemoryConnector()
    heartbeats = Heartbeats(engine, LE_10_DECEMBRE)
    tache = tache_rattrapage_linkedin(Settings(_env_file=None))
    app = construire_app(
        connector, heartbeats, (tache,), pipeline_adequation=lambda: pipeline or PipelineAlertant()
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


def test_la_tache_lit_le_texte_remet_la_reevaluation_en_file_et_ecrit_son_heartbeat(engine, pages):
    offre_id = offre_d_alerte(engine, 1)

    heartbeats, connector = _passer_la_tache(engine)

    assert pages.urls == ["https://www.linkedin.com/comm/jobs/view/4000000001/"]
    with Session(engine) as session:
        assert session.scalars(select(Apparition.texte)).one() == "Le texte lu sur la page."
    assert offre_id in _reevaluations(connector)
    assert heartbeats.derniere_reussite("rattrapage_linkedin") == LE_10_DECEMBRE.maintenant()


def test_interrupteur_coupe_aucune_requete_la_tache_le_dit_et_reussit(
    engine, pages, monkeypatch, caplog
):
    monkeypatch.setenv("LINKEDIN_LECTURE", "false")
    offre_d_alerte(engine, 1)

    with caplog.at_level(logging.INFO):
        heartbeats, connector = _passer_la_tache(engine)

    assert pages.urls == []
    assert _reevaluations(connector) == []
    assert "lecture coupée" in caplog.text
    assert heartbeats.derniere_reussite("rattrapage_linkedin") == LE_10_DECEMBRE.maintenant()


def test_la_tache_s_arrete_au_plafond_d_offres_par_passage_et_reprend_le_reste_ensuite(
    engine, pages, monkeypatch
):
    monkeypatch.setenv("LINKEDIN_RATTRAPAGE_PLAFOND", "2")
    ids = [offre_d_alerte(engine, numero) for numero in (1, 2, 3)]

    _, premier = _passer_la_tache(engine)
    assert len(pages.urls) == 2
    assert _reevaluations(premier) == [ids[2], ids[1]]  # les plus récentes d'abord

    pages.urls.clear()
    _, second = _passer_la_tache(engine)
    # Le pipeline factice n'enregistre pas d'Adéquation : les deux premières sont remises en file
    # sans relecture, la première (la plus ancienne) est lue.
    assert [u[-11:] for u in pages.urls] == ["4000000001/"]
    assert ids[0] in _reevaluations(second)


def test_apres_cinq_refus_passagers_sans_aucune_lecture_reussie_la_tache_echoue(
    engine, pages, caplog
):
    refus = LectureLinkedInRefusee("429", definitif=False)
    pages.refus = {f"{numero:02d}/": refus for numero in range(1, 9)}
    for numero in range(1, 9):
        offre_d_alerte(engine, numero)

    with caplog.at_level(logging.INFO):
        heartbeats, connector = _passer_la_tache(engine)

    assert len(pages.urls) == 5
    assert _reevaluations(connector) == []
    # Le bilan est journalisé avant l'échec : LinkedIn bloque peut-être, et le heartbeat vieillit.
    assert "lues=0 refus_passagers=5 refus_definitifs=0 remises_en_file=0" in caplog.text
    assert "arret=oui restantes=8" in caplog.text
    assert heartbeats.derniere_reussite("rattrapage_linkedin") is None
    assert [
        j["status"] for j in connector.jobs.values() if j["task_name"].startswith("planifiee")
    ] == ["failed"]


def test_un_arret_apres_au_moins_une_lecture_reussie_est_un_succes(engine, pages, caplog):
    refus = LectureLinkedInRefusee("429", definitif=False)
    # Les plus récentes sont lues d'abord : la 8e (la plus récente) réussit, puis 5 refus.
    pages.refus = {f"{numero:02d}/": refus for numero in range(1, 8)}
    for numero in range(1, 9):
        offre_d_alerte(engine, numero)

    with caplog.at_level(logging.INFO):
        heartbeats, _ = _passer_la_tache(engine)

    assert "lues=1 refus_passagers=5" in caplog.text
    assert "arret=oui" in caplog.text
    assert heartbeats.derniere_reussite("rattrapage_linkedin") == LE_10_DECEMBRE.maintenant()


def test_des_offres_anciennes_en_refus_passager_persistant_n_affament_pas_les_recentes(
    engine, pages, monkeypatch
):
    monkeypatch.setenv("LINKEDIN_RATTRAPAGE_PLAFOND", "10")
    vide = LectureLinkedInRefusee("La page n'a pas de description.")
    pages.refus = {f"{numero:02d}/": vide for numero in range(1, 6)}
    for numero in range(1, 21):
        ancienne = numero <= 5
        offre_d_alerte(
            engine, numero, vue_le=datetime(2026, 11 if ancienne else 12, numero, tzinfo=UTC)
        )

    lues = set()
    for _ in range(3):
        pages.urls.clear()
        _passer_la_tache(engine)
        lues |= {url[-3:-1] for url in pages.urls}

    assert {f"{numero:02d}" for numero in range(6, 21)} <= lues


def test_le_bilan_est_journalise_avec_lues_refus_et_remises_en_file(engine, pages, caplog):
    pages.refus = {
        "02/": LectureLinkedInRefusee("429", definitif=False),
        "03/": LectureLinkedInRefusee("404", definitif=True),
    }
    for numero in (1, 2, 3):
        offre_d_alerte(engine, numero)

    with caplog.at_level(logging.INFO):
        _passer_la_tache(engine)

    assert "lues=1 refus_passagers=1 refus_definitifs=1 remises_en_file=1" in caplog.text


def test_une_offre_a_l_aveugle_n_est_ni_devoilee_ni_notifiee(engine, pages):
    a_l_aveugle = offre_d_alerte(engine, 1)
    au_golden_set(engine, a_l_aveugle, origine="alerte")

    _, connector = _passer_la_tache(engine)

    assert _reevaluations(connector) == [a_l_aveugle]
    assert NOM_TRAVAIL_ALERTE_IMMEDIATE not in [j["task_name"] for j in connector.jobs.values()]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).where(OffreGolden.devoilee_le.is_not(None))) == 0


def test_la_tache_ne_ferme_pas_la_file_du_worker_qui_l_a_ouverte(engine, pages):
    offre_d_alerte(engine, 1)

    _, connector = _passer_la_tache(engine)

    # Seule la fermeture du scénario de test : fermer l'App du worker en sortant de la tâche
    # fermerait son pool de connexions.
    assert connector.states.count("closed_async") == 1


def test_le_bilan_donne_le_total_a_lire_avant_plafond_et_ce_qui_reste(
    engine, pages, monkeypatch, caplog
):
    monkeypatch.setenv("LINKEDIN_RATTRAPAGE_PLAFOND", "2")
    for numero in (1, 2, 3, 4):
        offre_d_alerte(engine, numero)
    offre_d_alerte(engine, 5, echouee=True)  # déjà en échec définitif

    with caplog.at_level(logging.INFO):
        _passer_la_tache(engine)

    assert "a_lire=4 deja_en_echec=1 lues=2" in caplog.text
    assert "restantes=2" in caplog.text


def test_le_pipeline_d_adequation_du_worker_lit_avec_les_pages_du_processus(monkeypatch):
    from assistant_emploi.adequation.pipeline import PipelineAdequation
    from assistant_emploi.worker import app as app_worker

    pages = PagesFactices()
    vus = {}
    monkeypatch.setattr(processus, "pages_linkedin_du_processus", lambda: pages)
    client_site = object()
    monkeypatch.setattr(processus, "client_ats_du_processus", lambda: None)
    monkeypatch.setattr(processus, "client_site_du_processus", lambda: client_site)
    monkeypatch.setattr(
        PipelineAdequation,
        "depuis_reglages",
        classmethod(
            lambda cls, reglages, engine, client_ats=None, pages_linkedin=None, client_site=None: (
                vus.update(pages=pages_linkedin, client_site=client_site)
            )
        ),
    )
    monkeypatch.setattr(app_worker, "get_engine", lambda: None)

    app_worker._pipeline_adequation.__wrapped__()

    assert vus["pages"] is pages
    assert vus["client_site"] is client_site  # Workday CXS : le client poli du processus


def test_la_reevaluation_mise_en_file_est_evaluee_avec_reevaluer(engine, pages):
    offre_id = offre_d_alerte(engine, 1)
    pipeline = PipelineAlertant()

    _passer_la_tache(engine, pipeline)

    # Sans `reevaluer=True`, le pipeline rendrait l'Adéquation existante : un travail pour rien.
    assert pipeline.appels == [(offre_id, True)]


def test_un_passage_qui_franchit_minuit_est_confronte_a_la_sauvegarde_du_lendemain():
    with pytest.raises(FenetreDeSauvegardeError):  # 23 h 30 + 4 h 42 de passage
        verifier_hors_fenetre_de_sauvegarde("30 23 * * *", duree=timedelta(hours=4, minutes=42))


def test_un_passage_du_29_mars_compte_l_heure_d_ete_sautee():
    # 1 h 30 + 1 h 22 : 2 h 52 à l'heure murale, mais 3 h 52 en vrai le 29 mars 2026.
    with pytest.raises(FenetreDeSauvegardeError):
        verifier_hors_fenetre_de_sauvegarde(
            "30 1 * * *",
            HorlogeReglable(datetime(2026, 1, 5, tzinfo=PARIS)),
            duree=timedelta(minutes=82),
        )


def test_lecture_coupee_le_pipeline_du_worker_ne_construit_pas_les_pages_linkedin(monkeypatch):
    from assistant_emploi.worker import app as app_worker

    def interdit():
        raise AssertionError("un client HTTP serait créé pour rien")

    monkeypatch.setattr(processus, "pages_linkedin_du_processus", interdit)
    monkeypatch.setattr(processus, "client_ats_du_processus", lambda: None)
    monkeypatch.setenv("LINKEDIN_LECTURE", "false")
    monkeypatch.setattr(app_worker, "get_engine", lambda: None)
    monkeypatch.setattr(
        "assistant_emploi.adequation.pipeline.PipelineAdequation.depuis_reglages",
        classmethod(lambda cls, *args, **kwargs: None),
    )

    app_worker._pipeline_adequation.__wrapped__()
