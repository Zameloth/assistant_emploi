import pytest
from pydantic import ValidationError

from assistant_emploi.config import Settings


def test_la_fenetre_de_deduplication_vaut_30_jours_par_defaut():
    assert Settings().fenetre_deduplication_jours == 30


@pytest.mark.parametrize("jours", [30, 45])
def test_la_fenetre_accepte_les_bornes(jours):
    assert Settings(fenetre_deduplication_jours=jours).fenetre_deduplication_jours == jours


@pytest.mark.parametrize("jours", [29, 46])
def test_la_fenetre_hors_de_30_a_45_jours_est_refusee(jours):
    with pytest.raises(ValidationError):
        Settings(fenetre_deduplication_jours=jours)


def test_le_delai_entre_deux_lectures_linkedin_se_regle_et_n_est_jamais_negatif(monkeypatch):
    assert Settings(_env_file=None).linkedin_delai_lectures == 30.0
    monkeypatch.setenv("LINKEDIN_DELAI_LECTURES", "12.5")
    assert Settings(_env_file=None).linkedin_delai_lectures == 12.5
    monkeypatch.setenv("LINKEDIN_DELAI_LECTURES", "-1")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_la_lecture_linkedin_est_active_par_defaut_et_se_coupe(monkeypatch):
    assert Settings(_env_file=None).linkedin_lecture is True
    monkeypatch.setenv("LINKEDIN_LECTURE", "false")
    assert Settings(_env_file=None).linkedin_lecture is False
