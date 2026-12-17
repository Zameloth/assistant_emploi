"""La distance d'édition (#114) : mots et ponctuation du texte lu, sans la mise en forme LaTeX."""

import pytest

from assistant_emploi.redaction.distance import distance_d_edition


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


def test_une_mise_en_forme_seule_ne_compte_pas():
    assert distance_d_edition("Un~texte \\textbf{fort}", "Un texte fort") == (0, 3)


def test_les_caracteres_echappes_valent_leur_caractere():
    assert distance_d_edition("Une hausse de 50\\% du CA", "Une hausse de 50% du CA") == (0, 7)


def test_la_ponctuation_est_un_jeton_a_part():
    # « motivée. » contre « motivée ! » : un seul remplacement, pas deux mots changés
    assert distance_d_edition("Bonjour, je suis motivée.", "Bonjour, je suis motivée !") == (1, 6)


def test_l_apostrophe_typographique_vaut_l_apostrophe_droite():
    assert distance_d_edition("l\u2019équipe", "l'équipe") == (0, 3)
