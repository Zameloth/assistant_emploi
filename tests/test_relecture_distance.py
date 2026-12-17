"""La distance d'édition au mot (#114) : le nombre de mots changés, et la longueur de référence."""

import pytest

from assistant_emploi.redaction.relecture import distance_d_edition


@pytest.mark.parametrize(
    ("avant", "apres", "attendu"),
    [
        ("un deux trois", "un deux trois", (0, 3)),
        ("un deux trois", "un autre trois", (1, 3)),
        ("un deux", "un deux trois quatre", (2, 4)),
        ("un deux trois quatre", "quatre", (3, 4)),
        ("", "", (0, 0)),
        ("a  b\nc", "a b c", (0, 3)),
    ],
)
def test_la_distance_compte_les_mots_ajoutes_retires_ou_remplaces(avant, apres, attendu):
    assert distance_d_edition(avant, apres) == attendu
