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
