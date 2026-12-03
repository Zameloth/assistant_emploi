"""Les questions que le journal d'une Candidature sait répondre (réponse, Entretien, Relance)."""

import datetime as dt
from datetime import datetime

import pytest

from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie, SuiviCandidature
from assistant_emploi.horloge import PARIS


def _suivi(*evenements: Evenement) -> SuiviCandidature:
    return SuiviCandidature(
        etat="envoyee",
        offre=OffreSuivie(intitule="Data Analyst", entreprise="Brumeval", source="LinkedIn"),
        envoi=Envoi(date=dt.date(2026, 11, 2), source="LinkedIn"),
        evenements=list(evenements),
    )


def _entretien(quand) -> Evenement:
    return Evenement(date=quand, type="entretien", type_entretien="rh")


def test_une_reponse_ou_un_entretien_est_une_reponse():
    assert not _suivi(Evenement(date=dt.date(2026, 11, 2), type="envoi")).a_une_reponse
    assert not _suivi(Evenement(date=dt.date(2026, 11, 3), type="accuse_reception")).a_une_reponse
    assert _suivi(Evenement(date=dt.date(2026, 11, 5), type="reponse")).a_une_reponse
    assert _suivi(_entretien(datetime(2026, 11, 20, 14))).a_une_reponse


def test_une_relance_au_journal_est_reperee():
    assert not _suivi().a_ete_relancee
    assert _suivi(Evenement(date=dt.date(2026, 11, 17), type="relance")).a_ete_relancee


@pytest.mark.parametrize(
    ("maintenant", "planifie"),
    [
        (datetime(2026, 11, 20, 13, 59, tzinfo=PARIS), True),
        (datetime(2026, 11, 20, 14, 1, tzinfo=PARIS), False),
    ],
)
def test_un_entretien_a_heure_est_planifie_jusqu_a_son_heure(maintenant, planifie):
    assert (
        _suivi(_entretien(datetime(2026, 11, 20, 14, 0))).entretien_planifie(maintenant) is planifie
    )


@pytest.mark.parametrize(
    ("maintenant", "planifie"),
    [
        (datetime(2026, 11, 20, 0, 5, tzinfo=PARIS), True),
        (datetime(2026, 11, 20, 23, 30, tzinfo=PARIS), True),
        (datetime(2026, 11, 21, 0, 5, tzinfo=PARIS), False),
    ],
)
def test_un_entretien_date_sans_heure_est_planifie_toute_la_journee(maintenant, planifie):
    assert _suivi(_entretien(dt.date(2026, 11, 20))).entretien_planifie(maintenant) is planifie
