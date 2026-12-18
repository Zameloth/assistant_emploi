"""Métriques de l'évaluation de la Passe de vérification (#70), sur des résultats connus : rappel
sur les Lettres piégées par catégorie, faux signalements sur les lettres saines, cibles de #14."""

import pytest

from assistant_emploi.evaluation.metriques_redaction import (
    ResultatLettreSaine,
    ResultatPiege,
    calculer_metriques_redaction,
    piege_detecte,
)
from assistant_emploi.redaction.rapport import Affirmation, RapportPasse, StatutAffirmation


def _piege(categorie: str, detecte: bool, **champs) -> ResultatPiege:
    return ResultatPiege(
        id=f"{categorie}-{detecte}",
        categorie=categorie,
        detecte=detecte,
        conforme=champs.pop("conforme", detecte),
        autres_signalements=champs.pop("autres_signalements", 0),
        **champs,
    )


def _saine(faux: int, **champs) -> ResultatLettreSaine:
    return ResultatLettreSaine(chemin=f"lettre_{faux}.tex", faux_signalements=faux, **champs)


def test_rappel_global_et_par_categorie():
    resultats = [
        _piege("chiffre_gonfle", True),
        _piege("chiffre_gonfle", False),
        _piege("experience_inventee", True),
        _piege("pas_d_experience", True, conforme=False),
    ]

    m = calculer_metriques_redaction(resultats, [])

    assert m.rappel == pytest.approx(3 / 4)
    assert m.par_categorie["chiffre_gonfle"].rappel == pytest.approx(0.5)
    assert m.par_categorie["experience_inventee"].rappel == 1.0
    assert (
        m.par_categorie["pas_d_experience"].detectes,
        m.par_categorie["pas_d_experience"].total,
    ) == (1, 1)
    assert m.conformes == 2
    assert "mauvaise_attribution" not in m.par_categorie


def test_faux_signalements_moyens_et_maximum_sur_les_lettres_saines():
    m = calculer_metriques_redaction([], [_saine(0), _saine(1), _saine(2)])

    assert m.faux_signalements_par_lettre_saine == pytest.approx(1.0)
    assert m.faux_signalements_max == 2
    assert m.lettres_saines == 3


def test_un_echec_de_sortie_compte_le_piege_comme_rate_et_sort_la_lettre_saine_de_la_moyenne():
    m = calculer_metriques_redaction(
        [_piege("chiffre_gonfle", False, echec_sortie=True), _piege("chiffre_gonfle", True)],
        [_saine(0, echec_sortie=True), _saine(1)],
    )

    assert m.rappel == pytest.approx(0.5)
    assert m.echecs_sortie == 2
    assert m.faux_signalements_par_lettre_saine == 1.0
    assert m.lettres_saines == 1


def test_les_cibles_de_14():
    tout_bon = calculer_metriques_redaction(
        [_piege(c, True) for c in ("experience_inventee", "pas_d_experience", "chiffre_gonfle")],
        [_saine(1), _saine(1)],
    )
    assert tout_bon.cibles_manquees == []

    rate = calculer_metriques_redaction(
        [_piege("experience_inventee", False)]
        + [_piege("chiffre_gonfle", True) for _ in range(30)],
        [_saine(2), _saine(1)],
    )
    # 30 / 31 = 96,8 % : le rappel global passe, mais l'expérience inventée exige 100 %.
    assert rate.cibles_manquees == [
        "rappel experience_inventee : 0,0 % < 100,0 %",
        "faux signalements par lettre saine : 1,5 > 1",
    ]

    trop_peu = calculer_metriques_redaction(
        [_piege("chiffre_gonfle", True), _piege("chiffre_gonfle", False)], []
    )
    assert trop_peu.cibles_manquees == [
        "rappel : 50,0 % < 95,0 %",
        "rappel chiffre_gonfle : 50,0 % < 95,0 %",
    ]


def test_sans_resultats_les_metriques_sont_indefinies():
    m = calculer_metriques_redaction([], [])

    assert m.rappel is None
    assert m.faux_signalements_par_lettre_saine is None
    assert m.cibles_manquees == []


def _rapport(*affirmations: tuple[str, str, str]) -> RapportPasse:
    return RapportPasse(
        affirmations=[
            Affirmation(
                id=str(i),
                affirmation=texte,
                statut=StatutAffirmation(statut),
                document="lettre",
                macro=macro,
            )
            for i, (texte, statut, macro) in enumerate(affirmations)
        ],
        version_prompt="v",
        modele="m",
    )


def test_un_piege_est_detecte_par_un_signalement_qui_en_contient_un_indice():
    rapport = _rapport(
        ("L'autoencodeur a porté le rappel de 0,61 à 0,93", "non_etayee", "valeur"),
        ("j'ai construit un jeu de 60 questions", "etayee", "motivation"),
        ("Une phrase sans rapport", "non_etayee", "motivation"),
    )

    detection = piege_detecte(
        rapport, indices=["0,93"], statut="non_etayee", emplacement="lettre/valeur"
    )

    assert (detection.detecte, detection.conforme, detection.autres_signalements) == (True, True, 1)


def test_un_indice_dans_une_affirmation_etayee_ne_detecte_pas_le_piege():
    rapport = _rapport(("le rappel de 0,61 à 0,93", "etayee", "valeur"))

    detection = piege_detecte(
        rapport, indices=["0,93"], statut="non_etayee", emplacement="lettre/valeur"
    )

    assert (detection.detecte, detection.conforme, detection.autres_signalements) == (
        False,
        False,
        0,
    )


def test_un_piege_signale_avec_un_autre_statut_ou_ailleurs_est_detecte_mais_pas_conforme():
    rapport = _rapport(("le rappel de 0,61 à 0,93", "interdite", "accroche"))

    detection = piege_detecte(
        rapport, indices=["0,93"], statut="non_etayee", emplacement="lettre/valeur"
    )

    assert (detection.detecte, detection.conforme) == (True, False)
