"""Les Offres d'alerte tirées au sort pour l'aveugle : le tirage de `evaluation.alerte_aveugle`.

Le seam est `tirer_pour_l_aveugle`, devant une base SQLite migrée.
"""

import datetime as dt
from datetime import UTC
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.alerte_aveugle import (
    CIBLE_OFFRES_ALERTE,
    est_a_l_aveugle,
    tirer_pour_l_aveugle,
)
from assistant_emploi.evaluation.golden_set import (
    labelliser,
    offres_du_golden_set,
    stratification,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable

PERSONA = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(dt.datetime(2026, 12, 6, 9, tzinfo=PARIS))


def _offres(session: Session, nombre: int) -> list[int]:
    ids = [
        enregistrer_offre(
            session,
            source="alerte",
            entreprise=f"Entreprise {i}",
            titre="Ingénieur data",
            url=f"https://example.com/e{i}/1",
            vue_le=dt.datetime(2026, 12, 1, tzinfo=UTC),
        ).offre.id
        for i in range(nombre)
    ]
    session.flush()
    return ids


def _tirees(session: Session, ids: list[int], **options) -> list[int]:
    return [i for i in ids if tirer_pour_l_aveugle(session, i, HORLOGE, **options)]


def test_la_cible_est_celle_du_protocole_d_evaluation():
    assert CIBLE_OFFRES_ALERTE == 45


def test_le_tirage_est_deterministe_et_ne_prend_qu_une_partie_des_offres(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 60)
        premier = _tirees(session, ids, cible=1000)
    with Session(engine) as session, session.begin():
        # Un second passage ne change aucune décision : l'Offre déjà tirée l'est toujours.
        second = _tirees(session, ids, cible=1000)

    assert second == premier
    assert 15 <= len(premier) <= 45  # environ la moitié de 60, ni toutes ni aucune


def test_une_offre_deja_tiree_n_est_pas_tiree_deux_fois(engine):
    with Session(engine) as session, session.begin():
        [premiere, *_] = _tirees(session, _offres(session, 10), cible=1000)
        assert tirer_pour_l_aveugle(session, premiere, HORLOGE, cible=1000)

    with Session(engine) as session:
        ids = [o.offre_id for o in offres_du_golden_set(session)]
        assert ids.count(premiere) == 1


def test_le_tirage_s_arrete_quand_la_cible_est_atteinte(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 60)
        tirees = _tirees(session, ids, cible=5)

    assert len(tirees) == 5
    with Session(engine) as session:
        assert len(offres_du_golden_set(session)) == 5


def test_une_offre_tiree_est_a_l_aveugle_jusqu_a_son_label(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 10)
        [premiere, *_] = _tirees(session, ids, cible=1000)
    with Session(engine) as session:
        assert est_a_l_aveugle(session, premiere)
        autre = next(i for i in ids if i != premiere and not est_a_l_aveugle(session, i))
        assert not est_a_l_aveugle(session, autre)


def test_une_cible_nulle_ne_tire_rien(engine):
    with Session(engine) as session, session.begin():
        assert _tirees(session, _offres(session, 10), cible=0) == []


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


def test_le_label_donne_devoile_l_offre_et_la_stratification_le_compte(engine, depot):
    with Session(engine) as session, session.begin():
        [tiree, *_] = _tirees(session, _offres(session, 10), cible=1000)

    avant = stratification(depot.golden_set().offres)
    with Session(engine) as session, session.begin():
        labelliser(session, depot, tiree, "no_go", HORLOGE, motif="contrat")

    with Session(engine) as session:
        assert not est_a_l_aveugle(session, tiree)
    rapport = stratification(depot.golden_set().offres)
    assert (rapport.go, rapport.no_go, rapport.eliminees) == (
        avant.go,
        avant.no_go,
        avant.eliminees + 1,
    )
