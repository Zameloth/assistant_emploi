"""Score 0–100 et drapeau d'incohérence (#43)."""

import pytest

from assistant_emploi.adequation import (
    ChampsOffre,
    calculer_score,
    drapeau_incoherence,
    noter_contrat,
    noter_langue,
)
from assistant_emploi.depot.fichiers import load_attentes


@pytest.fixture(scope="module")
def attentes(persona):
    return load_attentes(persona / "attentes.yaml")


def _tous(poids, valeur):
    return {nom: valeur for nom, _ in poids.items()}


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
    assert drapeau_incoherence("postuler", 49.9) is True


def test_postuler_a_50_ou_plus_ne_leve_pas_le_drapeau(attentes):
    assert drapeau_incoherence("postuler", 50) is False


def test_passer_a_70_ou_plus_leve_le_drapeau(attentes):
    assert drapeau_incoherence("passer", 70) is True


def test_passer_sous_70_ne_leve_pas_le_drapeau(attentes):
    assert drapeau_incoherence("passer", 69.9) is False


def test_un_verdict_conditionnel_ne_leve_jamais_le_drapeau(attentes):
    assert drapeau_incoherence("postuler_sous_condition", 20) is False


def test_une_note_numerique_entre_0_et_1_est_acceptee(attentes):
    appreciations = _tous(attentes.poids, "coince")
    appreciations["contrat"] = 0.5

    assert calculer_score(appreciations, attentes.poids) == pytest.approx(5 * 0.5 / 102.5 * 100)


@pytest.mark.parametrize("note", [-0.1, 1.1])
def test_une_note_hors_de_0_1_est_refusee(note, attentes):
    with pytest.raises(ValueError, match="contrat"):
        calculer_score({"contrat": note}, attentes.poids)


@pytest.mark.parametrize(
    ("contrat", "note"),
    [("cdi", 1), ("cdd", 0.5), ("contrat_pro", 0.5), ("freelance", 0.5), (None, 0.5)],
)
def test_le_critere_contrat_est_note_depuis_le_contrat_extrait(contrat, note):
    assert noter_contrat(ChampsOffre(contrat=contrat).contrat) == note


def test_le_poids_du_persona_s_enumere(attentes):
    poids = dict(attentes.poids.items())

    assert poids["nature_technique"] == 30
    assert sum(poids.values()) == 102.5


@pytest.mark.parametrize(
    ("langue", "appreciation"), [("fr", "colle"), ("en", "coince"), (None, "inconnu")]
)
def test_le_critere_langue_est_note_depuis_la_langue_detectee(langue, appreciation):
    assert noter_langue(langue) == appreciation
