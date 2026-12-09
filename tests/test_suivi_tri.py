"""La tâche planifiée « ignorée » : une Offre sans décision passe en « ignorée » 14 jours
(`attentes.yaml`) après son entrée dans la pile ; l'horloge est réglable."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from assistant_emploi.db import get_engine
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.presentation import presenter
from assistant_emploi.suivi.tri import ecarter, lire_fiche, lire_tri, plus_tard
from assistant_emploi.worker import processus
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
LE_3_DECEMBRE = HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS))


@pytest.fixture
def passer_la_tache(tmp_path, monkeypatch):
    """Fait tourner la tâche planifiée « offres_ignorees » le 3 décembre 2026, sur le Dépôt du
    persona (délai « ignorée » de 14 jours)."""
    depot = depot_factice(PERSONA, tmp_path / "depot")
    monkeypatch.setattr(processus, "depot_du_processus", lambda: depot)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: LE_3_DECEMBRE)
    get_engine.cache_clear()
    tache = next(t for t in TACHES_PLANIFIEES if t.nom == "offres_ignorees")
    yield lambda: asyncio.run(tache.executer(None))
    get_engine.cache_clear()


def _evaluee_le(jour: int, mois: int = 11) -> datetime:
    return datetime(2026, mois, jour, 8, tzinfo=UTC)


def test_une_offre_sans_decision_passe_en_ignoree_14_jours_apres_son_entree_dans_la_pile(
    evaluer, passer_la_tache, session
):
    ancienne = evaluer("Pixelia", evaluee_le=_evaluee_le(19))
    recente = evaluer("Cobaltix", evaluee_le=_evaluee_le(20))

    passer_la_tache()

    assert lire_fiche(session, ancienne).decision == "ignoree"
    assert lire_fiche(session, recente).decision is None
    assert [o.offre.id for o in lire_tri(session).pile] == [recente]


def test_plus_tard_n_est_pas_une_decision_mais_pas_interesse_en_est_une(
    evaluer, passer_la_tache, session
):
    en_attente = evaluer("Pixelia", evaluee_le=_evaluee_le(1))
    ecartee = evaluer("Cobaltix", evaluee_le=_evaluee_le(1))
    plus_tard(session, en_attente, LE_3_DECEMBRE)
    ecarter(session, ecartee, LE_3_DECEMBRE, note="trop loin")
    session.commit()

    passer_la_tache()

    session.expire_all()
    assert lire_fiche(session, en_attente).decision == "ignoree"
    assert lire_fiche(session, ecartee).decision == "ecartee"
    assert lire_tri(session).plus_tard == []


def test_une_offre_eliminee_ne_passe_jamais_en_ignoree(evaluer, passer_la_tache, session):
    eliminee = evaluer("Pixelia", elimination="pre_tri", evaluee_le=_evaluee_le(1))
    a_passer = evaluer("Cobaltix", verdict="passer", score=20.0, evaluee_le=_evaluee_le(1))

    passer_la_tache()

    assert lire_fiche(session, eliminee).decision is None
    assert lire_fiche(session, a_passer).decision == "ignoree"


def test_une_offre_a_l_aveugle_ne_passe_jamais_en_ignoree_ni_ne_trahit_son_pre_tri(
    evaluer, a_l_aveugle, passer_la_tache, session
):
    eliminee = a_l_aveugle(evaluer("Pixelia", elimination="pre_tri", evaluee_le=_evaluee_le(1)))
    ordinaire = a_l_aveugle(evaluer("Cobaltix", evaluee_le=_evaluee_le(1)))

    passer_la_tache()

    assert lire_fiche(session, eliminee).decision is None
    assert lire_fiche(session, ordinaire).decision is None
    assert {o.offre.id for o in lire_tri(session).pile} == {eliminee, ordinaire}


def test_une_offre_tirage_ne_passe_jamais_en_ignoree_non_plus(
    evaluer, a_l_aveugle, passer_la_tache, session
):
    eliminee = a_l_aveugle(
        evaluer("Pixelia", elimination="pre_tri", evaluee_le=_evaluee_le(1)), "tirage"
    )
    a_passer = a_l_aveugle(
        evaluer("Cobaltix", verdict="passer", score=20.0, evaluee_le=_evaluee_le(1)), "tirage"
    )

    passer_la_tache()

    assert lire_fiche(session, eliminee).decision is None
    assert lire_fiche(session, a_passer).decision is None
    assert {o.offre.id for o in lire_tri(session).pile} == {eliminee, a_passer}


@pytest.mark.parametrize("origine", ["alerte", "tirage"])
def test_le_delai_d_une_offre_a_l_aveugle_court_depuis_son_devoilement(
    evaluer, a_l_aveugle, passer_la_tache, session, origine
):
    from assistant_emploi.evaluation.golden_set import devoiler

    # Évaluées il y a 25 jours, jamais présentées : sans le dévoilement, elles seraient ignorées.
    recente = a_l_aveugle(evaluer("Pixelia", evaluee_le=_evaluee_le(8)), origine)
    ancienne = a_l_aveugle(evaluer("Cobaltix", evaluee_le=_evaluee_le(8)), origine)
    devoiler(session, recente, HorlogeReglable(datetime(2026, 12, 2, 8, tzinfo=UTC)))
    devoiler(session, ancienne, HorlogeReglable(datetime(2026, 11, 10, 8, tzinfo=UTC)))
    session.commit()

    passer_la_tache()

    session.expire_all()
    assert [lire_fiche(session, o).decision for o in (recente, ancienne)] == [None, "ignoree"]


def test_le_delai_court_depuis_la_premiere_adequation_meme_apres_une_reevaluation(
    evaluer, passer_la_tache, session
):
    offre_id = evaluer("Pixelia", evaluee_le=_evaluee_le(19))
    assert evaluer("Pixelia", evaluee_le=_evaluee_le(2, mois=12)) == offre_id

    passer_la_tache()

    assert lire_fiche(session, offre_id).decision == "ignoree"


def test_le_delai_court_depuis_la_presentation_par_un_digest_ou_une_alerte(
    evaluer, passer_la_tache, session
):
    presentee_tard = evaluer("Pixelia", evaluee_le=_evaluee_le(19))
    alertee_tard = evaluer("Cobaltix", evaluee_le=_evaluee_le(19))
    presentee_tot = evaluer("Verdalia", evaluee_le=_evaluee_le(19))
    jamais_presentee = evaluer("Lumidoc", evaluee_le=_evaluee_le(19))
    presenter(
        session, [presentee_tard], par="digest", maintenant=datetime(2026, 12, 2, 8, tzinfo=UTC)
    )
    presenter(
        session, [alertee_tard], par="alerte", maintenant=datetime(2026, 12, 1, 8, tzinfo=UTC)
    )
    presenter(
        session, [presentee_tot], par="digest", maintenant=datetime(2026, 11, 19, 8, tzinfo=UTC)
    )
    session.commit()

    passer_la_tache()

    session.expire_all()
    assert [
        lire_fiche(session, o).decision
        for o in (presentee_tard, alertee_tard, presentee_tot, jamais_presentee)
    ] == [None, None, "ignoree", "ignoree"]
