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
    PART_TIREE,
    dans_le_tirage,
    empreinte_du_tirage,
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
            texte="Python, SQL.",
            vue_le=dt.datetime(2026, 12, 1, tzinfo=UTC),
        ).offre.id
        for i in range(nombre)
    ]
    session.flush()
    return ids


def _tirees(session: Session, ids: list[int], source="LinkedIn", horloge=HORLOGE, **options):
    return [i for i in ids if tirer_pour_l_aveugle(session, i, source, horloge, **options)]


def test_la_cible_est_celle_du_protocole_d_evaluation():
    assert CIBLE_OFFRES_ALERTE == 45
    assert PART_TIREE == 15


def test_le_hachage_du_tirage_est_stable():
    # Valeurs calculées à part (sha256 de « offre-d-alerte:<id> », 8 premiers octets, modulo 100).
    attendues = [65, 36, 37, 97, 31, 57, 2, 98, 67, 42, 92, 85]
    assert [empreinte_du_tirage(i) for i in range(1, 13)] == attendues
    assert [dans_le_tirage(i) for i in range(1, 13)] == [e < PART_TIREE for e in attendues]


def test_le_tirage_ne_prend_qu_une_partie_des_offres(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 100)
        tirees = _tirees(session, ids, cible=1000, par_source_et_jour=1000)

    assert tirees == [i for i in ids if dans_le_tirage(i)]
    assert 0 < len(tirees) < 40


def test_le_tirage_s_arrete_quand_la_cible_est_atteinte(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 60)
        tirees = _tirees(session, ids, cible=5, part=100, par_source_et_jour=1000)

    assert tirees == ids[:5]
    with Session(engine) as session:
        assert len(offres_du_golden_set(session)) == 5


def test_une_source_ne_tire_pas_plus_de_trois_offres_par_jour(engine):
    lendemain = HorlogeReglable(dt.datetime(2026, 12, 7, 9, tzinfo=PARIS))
    with Session(engine) as session, session.begin():
        ids = _offres(session, 30)
        linkedin = _tirees(session, ids[:10], "LinkedIn", part=100)
        wttj = _tirees(session, ids[10:20], "Welcome to the Jungle", part=100)
        encore = _tirees(session, ids[20:], "LinkedIn", lendemain, part=100)

    assert linkedin == ids[:3]
    assert wttj == ids[10:13]
    assert encore == ids[20:23]


def test_la_casse_de_la_source_ne_donne_pas_un_second_plafond(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 10)
        linkedin = _tirees(session, ids[:5], "LinkedIn", part=100)
        minuscules = _tirees(session, ids[5:], " linkedin ", part=100)

    assert (linkedin, minuscules) == (ids[:3], [])


def test_le_plafond_par_jour_est_celui_du_jour_de_paris(engine):
    """0 h 30 le 7 décembre à Paris est encore le 6 en UTC : le jour compté est celui de Paris."""
    tard = HorlogeReglable(dt.datetime(2026, 12, 6, 23, 30, tzinfo=PARIS))
    apres_minuit = HorlogeReglable(dt.datetime(2026, 12, 7, 0, 30, tzinfo=PARIS))
    with Session(engine) as session, session.begin():
        ids = _offres(session, 10)
        veille = _tirees(session, ids[:5], "LinkedIn", tard, part=100)
        lendemain = _tirees(session, ids[5:], "LinkedIn", apres_minuit, part=100)

    assert (veille, lendemain) == (ids[:3], ids[5:8])


def test_une_offre_deja_tiree_n_est_pas_tiree_deux_fois_et_reste_tiree(engine, depot):
    with Session(engine) as session, session.begin():
        [premiere, *_] = _tirees(session, _offres(session, 10), part=100)
        assert tirer_pour_l_aveugle(session, premiere, "LinkedIn", HORLOGE, part=100)
    with Session(engine) as session, session.begin():
        labelliser(session, depot, premiere, "go", HORLOGE)
    with Session(engine) as session, session.begin():
        assert tirer_pour_l_aveugle(session, premiere, "LinkedIn", HORLOGE, part=100)
    with Session(engine) as session:
        ids = [o.offre_id for o in offres_du_golden_set(session)]
        assert ids.count(premiere) == 1


def test_une_cible_nulle_ne_tire_rien(engine):
    with Session(engine) as session, session.begin():
        assert _tirees(session, _offres(session, 10), cible=0, part=100) == []


def test_une_offre_deja_vue_avec_son_score_n_est_jamais_tiree(engine, evaluer):
    deja_evaluee = evaluer("Pixelia", score=80.0)
    with Session(engine) as session, session.begin():
        assert not tirer_pour_l_aveugle(session, deja_evaluee, "LinkedIn", HORLOGE, part=100)
        assert not est_a_l_aveugle(session, deja_evaluee)


def test_une_offre_tiree_est_a_l_aveugle_jusqu_a_son_label(engine):
    with Session(engine) as session, session.begin():
        ids = _offres(session, 10)
        [premiere, *autres] = tirees = _tirees(session, ids, part=100)
    with Session(engine) as session:
        assert est_a_l_aveugle(session, premiere)
        autre = next(i for i in ids if i not in tirees)
        assert not est_a_l_aveugle(session, autre)


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


def test_le_label_donne_devoile_l_offre_et_la_stratification_le_compte(engine, depot):
    with Session(engine) as session, session.begin():
        [tiree, *_] = _tirees(session, _offres(session, 10), part=100)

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


def _offre_tirage(session: Session, entreprise: str = "Tirée") -> int:
    from assistant_emploi.adequation.factice import evaluer_offre_fictive
    from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser

    offre_id = evaluer_offre_fictive(session, entreprise, verdict="passer", score=31.0)
    ajouter_a_labelliser(session, offre_id, f"tirage_{offre_id}", HORLOGE, origine="tirage")
    return offre_id


def test_une_offre_tirage_est_a_l_aveugle_jusqu_a_son_label_et_se_devoile_par_le_depot(
    engine, depot
):
    from assistant_emploi.evaluation.alerte_aveugle import a_l_aveugle, devoiler_les_labellisees

    with Session(engine) as session, session.begin():
        offre_id = _offre_tirage(session)
    with Session(engine) as session:
        assert est_a_l_aveugle(session, offre_id)
        assert a_l_aveugle(session, [offre_id]) == {offre_id}

    with Session(engine) as session, session.begin():
        labelliser(session, depot, offre_id, "go", HORLOGE)
    # Le Dépôt l'emporte : même si la base a manqué le dévoilement, le fichier le déclenche. Une
    # Offre `tirage` n'a pas à remettre son Adéquation en file (son Entreprise cible est suivie).
    with Session(engine) as session, session.begin():
        assert devoiler_les_labellisees(session, depot, HORLOGE) == []
    with Session(engine) as session:
        assert not est_a_l_aveugle(session, offre_id)


def test_une_offre_tirage_ne_compte_ni_dans_la_cible_ni_dans_le_plafond_par_source(engine):
    with Session(engine) as session, session.begin():
        _offre_tirage(session)
        _offre_tirage(session, "Tirée 2")
        ids = _offres(session, 5)
        tirees = _tirees(session, ids, cible=2, part=100, par_source_et_jour=2)

    assert tirees == ids[:2]
