"""Score 0–100, drapeau d'incohérence et vérification des citations (#43)."""

from pathlib import Path

import pytest

from assistant_emploi.adequation import calculer_score, drapeau_incoherence
from assistant_emploi.depot.fichiers import load_attentes

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"


@pytest.fixture(scope="module")
def attentes():
    return load_attentes(PERSONA / "attentes.yaml")


def _tous(poids, valeur):
    return {nom: valeur for nom in type(poids).model_fields}


def test_tous_les_criteres_collent_donne_100(attentes):
    assert calculer_score(_tous(attentes.poids, "colle"), attentes.poids) == 100


def test_tous_les_criteres_coincent_donne_0(attentes):
    assert calculer_score(_tous(attentes.poids, "coince"), attentes.poids) == 0


def test_tous_les_criteres_inconnus_donne_50(attentes):
    assert calculer_score(_tous(attentes.poids, "inconnu"), attentes.poids) == 50


def test_le_score_suit_les_poids_du_persona(attentes):
    # Poids du persona (total 102,5) : nature technique 30 colle, ambition 25 coince,
    # stack 20 inconnue, le reste coince. (30 + 0,5 * 20) / 102,5 * 100 = 39,02.
    appreciations = _tous(attentes.poids, "coince")
    appreciations.update(nature_technique="colle", stack="inconnu")

    assert calculer_score(appreciations, attentes.poids) == pytest.approx(39.02, abs=0.01)


def test_un_critere_non_evalue_compte_comme_inconnu(attentes):
    assert calculer_score({"nature_technique": "colle"}, attentes.poids) == pytest.approx(
        (30 + 0.5 * 72.5) / 102.5 * 100
    )


def test_un_critere_inconnu_du_schema_est_refuse(attentes):
    with pytest.raises(ValueError, match="mood"):
        calculer_score({"mood": "colle"}, attentes.poids)


def test_postuler_sous_50_leve_le_drapeau(attentes):
    assert drapeau_incoherence("postuler", 49.9, attentes) is True


def test_postuler_a_50_ou_plus_ne_leve_pas_le_drapeau(attentes):
    assert drapeau_incoherence("postuler", 50, attentes) is False


def test_passer_au_niveau_de_l_alerte_immediate_leve_le_drapeau(attentes):
    # Le seuil du persona est 80 : un « passer » à 80 contredit un score qui déclencherait l'Alerte.
    assert drapeau_incoherence("passer", 80, attentes) is True
    assert drapeau_incoherence("passer", 79.9, attentes) is False


def test_un_verdict_conditionnel_ne_leve_jamais_le_drapeau(attentes):
    assert drapeau_incoherence("postuler_sous_condition", 20, attentes) is False
