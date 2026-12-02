from datetime import date

import pytest

from assistant_emploi.jours_ouvres import ajouter_jours_ouvres, est_ferie, est_jour_ouvre


@pytest.mark.parametrize(
    "jour",
    [
        date(2026, 1, 1),  # jour de l'an
        date(2026, 5, 1),  # fête du Travail
        date(2026, 5, 8),  # victoire 1945
        date(2026, 7, 14),  # fête nationale
        date(2026, 8, 15),  # assomption
        date(2026, 11, 1),  # toussaint
        date(2026, 11, 11),  # armistice
        date(2026, 12, 25),  # noël
    ],
)
def test_les_feries_fixes_ne_sont_pas_ouvres(jour):
    assert est_ferie(jour)
    assert not est_jour_ouvre(jour)


@pytest.mark.parametrize(
    "jour",
    [
        date(2025, 4, 21),  # lundi de Pâques 2025
        date(2025, 5, 29),  # Ascension 2025
        date(2025, 6, 9),  # lundi de Pentecôte 2025
        date(2026, 4, 6),  # lundi de Pâques 2026
        date(2026, 5, 14),  # Ascension 2026
        date(2026, 5, 25),  # lundi de Pentecôte 2026
        date(2024, 4, 1),  # lundi de Pâques 2024 (année bissextile)
    ],
)
def test_les_feries_mobiles_ne_sont_pas_ouvres(jour):
    assert est_ferie(jour)
    assert not est_jour_ouvre(jour)


def test_un_jour_ordinaire_est_ouvre():
    assert est_jour_ouvre(date(2026, 12, 2))  # mercredi
    assert not est_ferie(date(2026, 12, 2))


def test_le_week_end_nest_pas_ouvre_sans_etre_ferie():
    assert not est_jour_ouvre(date(2026, 12, 5))  # samedi
    assert not est_jour_ouvre(date(2026, 12, 6))  # dimanche
    assert not est_ferie(date(2026, 12, 5))


def test_ajouter_des_jours_ouvres_saute_week_end_et_feries():
    # le vendredi 1er mai 2026 est férié : 1 jour ouvré après le jeudi 30 avril = lundi 4 mai
    assert ajouter_jours_ouvres(date(2026, 4, 30), 1) == date(2026, 5, 4)
    # 5 jours ouvrés après lundi 4 mai : le vendredi 8 mai est férié
    assert ajouter_jours_ouvres(date(2026, 5, 4), 5) == date(2026, 5, 12)


def test_ajouter_zero_jour_ouvre_renvoie_la_date():
    assert ajouter_jours_ouvres(date(2026, 12, 5), 0) == date(2026, 12, 5)
