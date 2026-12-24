"""Le mode cohérence : 10 Offres du golden set labellisées il y a au moins deux semaines,
re-présentées sans leur Label, et l'accord de l'utilisateur avec lui-même."""

import dataclasses
import datetime as dt
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.coherence import (
    accord_de_coherence,
    offres_de_coherence,
    relabelliser,
)
from assistant_emploi.evaluation.golden_set import (
    LabelDejaDonne,
    ajouter_a_labelliser,
    labelliser,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.candidatures import OffreInconnue

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
AUJOURD_HUI = dt.datetime(2026, 12, 5, 9, tzinfo=PARIS)


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


def _labelliser_le(
    engine, depot, entreprise: str, jours_avant: int, valeur="go", origine="candidature"
) -> int:
    """Une Offre fictive, labellisée il y a `jours_avant` jours ; renvoie son identifiant."""
    jour = HorlogeReglable(AUJOURD_HUI - dt.timedelta(days=jours_avant))
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session,
            vue_le=jour.maintenant(),
            source="Welcome to the Jungle",
            entreprise=entreprise,
            titre="Ingénieur data",
            ville="Paris",
            url=f"https://example.com/{entreprise.lower()}/1",
            texte=f"Offre de {entreprise}.",
        ).offre
        ajouter_a_labelliser(
            session, offre.id, f"offre_{entreprise.lower()}", jour, origine=origine
        )
        session.flush()
        labelliser(session, depot, offre.id, valeur, jour)
        return offre.id


def _presentees(engine, depot) -> list[str]:
    with Session(engine) as session:
        return [
            o.entreprise
            for o in offres_de_coherence(session, depot.golden_set(), HorlogeReglable(AUJOURD_HUI))
        ]


def test_seules_les_offres_labellisees_depuis_deux_semaines_reviennent(engine, depot):
    _labelliser_le(engine, depot, "Ancienne", 20)
    _labelliser_le(engine, depot, "Limite", 14)
    _labelliser_le(engine, depot, "Recente", 13)

    assert sorted(_presentees(engine, depot)) == ["Ancienne", "Limite"]


def test_une_offre_d_alerte_ne_revient_pas_car_theo_a_vu_son_score(engine, depot):
    _labelliser_le(engine, depot, "Ancienne", 20)
    _labelliser_le(engine, depot, "Alertee", 20, origine="alerte")

    assert _presentees(engine, depot) == ["Ancienne"]


def test_une_offre_tirage_ne_revient_pas_non_plus(engine, depot):
    _labelliser_le(engine, depot, "Ancienne", 20)
    _labelliser_le(engine, depot, "Tiree", 20, origine="tirage")

    assert _presentees(engine, depot) == ["Ancienne"]


def test_au_plus_dix_offres_sont_representees(engine, depot):
    for i in range(12):
        _labelliser_le(engine, depot, f"Societe{i:02d}", 21)

    assert len(_presentees(engine, depot)) == 10


def test_la_selection_est_stable_d_un_appel_a_l_autre(engine, depot):
    for i in range(12):
        _labelliser_le(engine, depot, f"Societe{i:02d}", 21)

    assert _presentees(engine, depot) == _presentees(engine, depot)


def test_l_offre_representee_ne_montre_pas_son_label(engine, depot):
    _labelliser_le(engine, depot, "Ancienne", 20)

    with Session(engine) as session:
        [offre] = offres_de_coherence(session, depot.golden_set(), HorlogeReglable(AUJOURD_HUI))

    champs = {champ.name for champ in dataclasses.fields(offre)}
    assert not champs & {"valeur", "motif", "note", "label"}
    assert offre.texte == "Offre de Ancienne."


def test_l_accord_compare_le_nouveau_label_a_l_ancien(engine, depot):
    horloge = HorlogeReglable(AUJOURD_HUI)
    mêmes = [_labelliser_le(engine, depot, f"Pareille{i}", 20, "go") for i in range(3)]
    change = _labelliser_le(engine, depot, "Changee", 20, "go")
    with Session(engine) as session, session.begin():
        assert accord_de_coherence(session, depot.golden_set()).total == 0
        for offre_id in mêmes:
            relabelliser(session, depot.golden_set(), offre_id, "go", horloge)
        relabelliser(session, depot.golden_set(), change, "no_go", horloge)

    with Session(engine) as session:
        accord = accord_de_coherence(session, depot.golden_set())
        restantes = offres_de_coherence(session, depot.golden_set(), horloge)

    assert (accord.total, accord.identiques, accord.taux) == (4, 3, 0.75)
    assert restantes == []


def test_une_offre_relabellisee_ne_change_pas_le_golden_set(engine, depot):
    offre_id = _labelliser_le(engine, depot, "Ancienne", 20, "go")

    with Session(engine) as session, session.begin():
        relabelliser(session, depot.golden_set(), offre_id, "no_go", HorlogeReglable(AUJOURD_HUI))

    [ecrite] = [o for o in depot.golden_set().offres if o.id == "offre_ancienne"]
    assert ecrite.label.valeur == "go"


def test_une_offre_hors_de_la_selection_ne_se_relabellise_pas(engine, depot):
    recente = _labelliser_le(engine, depot, "Recente", 3)

    with pytest.raises(OffreInconnue), Session(engine) as session, session.begin():
        relabelliser(session, depot.golden_set(), recente, "go", HorlogeReglable(AUJOURD_HUI))


def test_sans_label_de_coherence_l_accord_est_inconnu(engine, depot):
    with Session(engine) as session:
        accord = accord_de_coherence(session, depot.golden_set())

    assert (accord.total, accord.taux) == (0, None)


def test_relabelliser_deux_fois_la_meme_offre_est_refuse(engine, depot):
    offre_id = _labelliser_le(engine, depot, "Ancienne", 20)
    horloge = HorlogeReglable(AUJOURD_HUI)
    with Session(engine) as session, session.begin():
        relabelliser(session, depot.golden_set(), offre_id, "go", horloge)

    with pytest.raises(LabelDejaDonne), Session(engine) as session, session.begin():
        relabelliser(session, depot.golden_set(), offre_id, "no_go", horloge)
