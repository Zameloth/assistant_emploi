"""Le travail d'Adéquation met en file, une fois l'Adéquation complète enregistrée, le travail
`alerte_immediate` ; celui-ci échoue et est réessayé tant qu'aucun appareil n'a reçu l'Alerte.

Tout passe par un vrai worker procrastinate sur une file en mémoire, vers le push factice."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, derniere_adequation
from assistant_emploi.db import get_engine
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.service import abonner
from assistant_emploi.travaux import mettre_en_file_adequation
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app

LE_4_DECEMBRE = HorlogeReglable(datetime(2026, 12, 4, 10, tzinfo=PARIS))


class PipelineDejaFait:
    """L'Adéquation est déjà enregistrée en base : le travail n'appelle aucun LLM."""

    def __init__(self, engine) -> None:
        self._engine = engine

    async def evaluer(self, offre_id: int, *, reevaluer: bool = False) -> AdequationLue:
        self.reevaluer = reevaluer
        with Session(self._engine) as session:
            adequation = derniere_adequation(session, offre_id)
        assert adequation is not None
        return adequation


@pytest.fixture
def push(engine, monkeypatch) -> PushFactice:
    push = PushFactice()
    monkeypatch.setattr(processus, "push_du_processus", lambda: push)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: LE_4_DECEMBRE)
    get_engine.cache_clear()
    with Session(engine) as session, session.begin():
        abonner(
            session,
            Destinataire("https://push.example/a", "pa", "aa"),
            libelle="iPhone",
            maintenant=datetime(2026, 12, 1, tzinfo=UTC),
        )
    yield push
    get_engine.cache_clear()


def _evaluer_dans_le_worker(engine, offre_id: int, *, reevaluer: bool = False) -> dict[str, dict]:
    """Les travaux de la file après passage du worker, par nom de tâche."""
    connector = InMemoryConnector()
    file = App(connector=connector)
    worker = construire_app(
        connector, Mock(), (), pipeline_adequation=lambda: PipelineDejaFait(engine)
    )

    async def scenario():
        async with file.open_async():
            await mettre_en_file_adequation(file, offre_id, reevaluer=reevaluer)
        await worker.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return {j["task_name"]: j for j in connector.jobs.values()}


def test_une_offre_marquee_declenche_l_alerte_immediate_apres_son_adequation(engine, evaluer, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    travaux = _evaluer_dans_le_worker(engine, offre)

    assert {nom: j["status"] for nom, j in travaux.items()} == {
        "adequation.evaluer": "succeeded",
        "notifications.alerte_immediate": "succeeded",
    }
    [envoi] = push.envoyees
    assert envoi.notification.titre == "91 · Ingénieur data · Pixelia"
    assert envoi.notification.url == f"/offres/{offre}"


def test_une_offre_a_l_aveugle_met_la_notification_neutre_en_file_quel_que_soit_son_score(
    engine, evaluer, a_l_aveugle, push
):
    haute = a_l_aveugle(evaluer("Pixelia", score=91.0, alerte=True))
    basse = a_l_aveugle(evaluer("Cobaltix", verdict="passer", score=12.0))

    for offre in (haute, basse):
        travaux = _evaluer_dans_le_worker(engine, offre)
        assert travaux["notifications.alerte_immediate"]["status"] == "succeeded"

    titres = {e.notification.titre for e in push.envoyees}
    assert titres == {"Une Offre à labelliser"}
    assert [e.notification.corps for e in push.envoyees] == [
        "Ingénieur data · Pixelia",
        "Ingénieur data · Cobaltix",
    ]


def test_une_reevaluation_de_rattrapage_ne_notifie_rien_meme_a_l_aveugle(
    engine, evaluer, a_l_aveugle, push
):
    """Le rattrapage du texte (#105) refait des Adéquations : une notification neutre en plus
    redirait à l'utilisateur « une Offre à labelliser » qu'il a déjà reçue, et un Verdict postuler
    tardif ne mérite pas une Alerte immédiate."""
    aveugle = a_l_aveugle(evaluer("Pixelia", score=91.0, alerte=True))
    ordinaire = evaluer("Cobaltix", score=91.0, alerte=True)

    for offre in (aveugle, ordinaire):
        travaux = _evaluer_dans_le_worker(engine, offre, reevaluer=True)
        assert list(travaux) == ["adequation.evaluer"]

    assert push.envoyees == []


def test_une_offre_non_marquee_ne_met_aucune_alerte_en_file(engine, evaluer, push):
    offre = evaluer("Pixelia", score=60.0, alerte=False)

    travaux = _evaluer_dans_le_worker(engine, offre)

    assert list(travaux) == ["adequation.evaluer"]
    assert push.envoyees == []


def test_une_alerte_qu_aucun_appareil_n_a_recue_est_reessayee_sans_refaire_l_adequation(
    engine, evaluer, push, session
):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    push.echouer("https://push.example/a", OSError("réseau"))

    travaux = _evaluer_dans_le_worker(engine, offre)

    assert travaux["adequation.evaluer"]["status"] == "succeeded"
    alerte = travaux["notifications.alerte_immediate"]
    assert (alerte["status"], alerte["attempts"]) == ("todo", 1)
    ligne = session.scalar(select(Adequation).where(Adequation.offre_id == offre))
    assert ligne.alerte_envoyee_le is None


def test_sans_push_configure_l_alerte_echoue_au_lieu_de_se_perdre(engine, evaluer, monkeypatch):
    def non_configure():
        raise processus.PushNonConfigure("Web Push non configuré")

    monkeypatch.setattr(processus, "push_du_processus", non_configure)
    get_engine.cache_clear()
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    travaux = _evaluer_dans_le_worker(engine, offre)

    assert travaux["adequation.evaluer"]["status"] == "succeeded"
    assert travaux["notifications.alerte_immediate"]["status"] != "succeeded"
