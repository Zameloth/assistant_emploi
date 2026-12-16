"""Les métriques du matching (#9, #69) : des fonctions pures, vérifiées sur des cas construits à
la main. Chaque valeur attendue se compte sur la liste d'Offres du test, pas avec la formule."""

from dataclasses import replace
from decimal import Decimal

from assistant_emploi.evaluation.metriques import (
    Dispersion,
    ResultatOffre,
    SeuilAlerte,
    auc_du_score,
    calculer_metriques,
    dispersion_des_repetitions,
    matrice_de_confusion,
    precision_alerte,
    rappel_go,
    seuil_alerte_immediate,
    taux_fausse_elimination,
    taux_no_go_eliminatoires_elimines_pre_tri,
    taux_no_go_elimines_pre_tri,
)


def offre(id: str, label: str, **champs) -> ResultatOffre:
    return ResultatOffre(id=id, label=label, **champs)


def test_la_fausse_elimination_est_la_part_des_go_eliminees_au_pre_tri():
    resultats = [
        offre("a", "go", elimination="pre_tri"),
        offre("b", "go", verdict="postuler", score=80),
        offre("c", "go", elimination="texte_complet", verdict="passer", score=20),
        offre("d", "go", verdict="passer", score=30),
        offre("e", "no-go", elimination="pre_tri"),
    ]

    # 1 go sur 4 éliminée au Pré-tri : l'élimination au texte complet est un autre étage.
    assert taux_fausse_elimination(resultats) == 0.25


def test_sans_aucune_go_la_fausse_elimination_est_indefinie():
    assert taux_fausse_elimination([offre("a", "no-go", elimination="pre_tri")]) is None


def test_les_no_go_elimines_au_pre_tri_sont_la_part_des_no_go_ecartees_par_le_pre_tri():
    resultats = [
        offre("a", "no-go", elimination="pre_tri"),
        offre("b", "no-go", verdict="passer", score=10),
        offre("c", "no-go", elimination="texte_complet", verdict="passer", score=5),
        offre("d", "no-go", verdict="postuler", score=70),
        offre("e", "go", elimination="pre_tri"),
    ]

    # 1 no-go sur 4 éliminée au Pré-tri : les go n'entrent pas dans le dénominateur.
    assert taux_no_go_elimines_pre_tri(resultats) == 0.25


def test_sans_aucune_no_go_les_no_go_elimines_au_pre_tri_sont_indefinis():
    assert taux_no_go_elimines_pre_tri([offre("a", "go", elimination="pre_tri")]) is None


def test_les_no_go_a_motif_eliminatoire_eliminees_au_pre_tri_ne_comptent_que_ces_no_go():
    resultats = [
        offre("a", "no-go", motif_eliminatoire=True, elimination="pre_tri"),
        offre("b", "no-go", motif_eliminatoire=True, elimination="texte_complet", verdict="passer"),
        offre("c", "no-go", motif_eliminatoire=True, verdict="postuler", score=70),
        offre("d", "no-go", elimination="pre_tri"),  # motif « autre » : hors du dénominateur
        offre("e", "no-go", verdict="passer", score=10),
        offre("f", "go", elimination="pre_tri"),
    ]

    # 1 no-go à motif éliminatoire sur 3 éliminée au Pré-tri ; sur tous les no-go : 2 sur 5.
    assert taux_no_go_eliminatoires_elimines_pre_tri(resultats) == 1 / 3
    assert taux_no_go_elimines_pre_tri(resultats) == 2 / 5


def test_sans_no_go_a_motif_eliminatoire_cette_part_est_indefinie():
    resultats = [offre("a", "no-go", elimination="pre_tri"), offre("b", "go", verdict="passer")]

    assert taux_no_go_eliminatoires_elimines_pre_tri(resultats) is None


RESULTATS = [
    offre("a", "go", verdict="postuler", score=90),
    offre("b", "go", verdict="postuler_sous_condition", score=60),
    offre("c", "go", verdict="passer", score=30),
    offre("d", "go", elimination="pre_tri"),
    offre("e", "no-go", verdict="postuler", score=75),
    offre("f", "no-go", verdict="passer", score=10),
    offre("g", "no-go", elimination="texte_complet", verdict="passer", score=5),
]


def test_la_matrice_croise_le_label_et_le_verdict_avec_une_colonne_pour_les_eliminees():
    matrice = matrice_de_confusion(RESULTATS)

    assert matrice == {
        ("go", "postuler"): 1,
        ("go", "postuler_sous_condition"): 1,
        ("go", "passer"): 1,
        ("go", "eliminee"): 1,
        ("no-go", "postuler"): 1,
        ("no-go", "postuler_sous_condition"): 0,
        ("no-go", "passer"): 1,
        ("no-go", "eliminee"): 1,
    }


def test_le_rappel_sur_go_compte_a_condition_comme_go_et_une_eliminee_comme_ratee():
    # 2 go sur 4 sont arrivées au Digest : « postuler » et « à condition ».
    assert rappel_go(RESULTATS) == 0.5


def test_sans_aucune_go_le_rappel_est_indefini():
    assert rappel_go([offre("e", "no-go", verdict="postuler", score=75)]) is None


def test_la_precision_de_l_alerte_immediate_est_la_part_des_alertes_labellisees_go():
    resultats = [
        offre("a", "go", verdict="postuler", score=95, alerte_immediate=True),
        offre("b", "go", verdict="postuler", score=90, alerte_immediate=True),
        offre("c", "no-go", verdict="postuler", score=85, alerte_immediate=True),
        offre("d", "go", verdict="postuler", score=70),  # pas d'alerte : hors du calcul
    ]

    assert precision_alerte(resultats) == 2 / 3


def test_sans_aucune_alerte_la_precision_est_indefinie():
    assert precision_alerte([offre("a", "go", verdict="postuler", score=70)]) is None


def scores(go: list[float], no_go: list[float]) -> list[ResultatOffre]:
    return [offre(f"g{i}", "go", score=s) for i, s in enumerate(go)] + [
        offre(f"n{i}", "no-go", score=s) for i, s in enumerate(no_go)
    ]


def test_l_auc_est_la_part_des_paires_go_no_go_bien_rangees():
    # Paires (go, no-go) : 90>75, 90>10, 60<75, 60>10 : 3 bien rangées sur 4.
    assert auc_du_score(scores([90, 60], [75, 10])) == 0.75


def test_l_auc_vaut_un_pour_un_classement_parfait_et_zero_pour_un_classement_inverse():
    assert auc_du_score(scores([90, 80], [20, 10])) == 1.0
    assert auc_du_score(scores([10, 20], [80, 90])) == 0.0


def test_une_egalite_de_score_compte_pour_une_demi_paire():
    # 80>50 (1) et 50=50 (0,5) : 1,5 sur 2.
    assert auc_du_score(scores([80, 50], [50])) == 0.75
    assert auc_du_score(scores([50], [50])) == 0.5


def test_l_auc_ignore_les_offres_sans_score_et_est_indefini_sans_les_deux_labels():
    assert auc_du_score([*scores([90], [10]), offre("x", "go", elimination="pre_tri")]) == 1.0
    assert auc_du_score(scores([90, 80], [])) is None
    assert auc_du_score(scores([], [10])) is None
    assert auc_du_score([offre("x", "go", elimination="pre_tri"), *scores([], [10])]) is None


def postuler(score: float, label: str, **champs) -> ResultatOffre:
    return offre(f"{label}{score}", label, verdict="postuler", score=score, **champs)


def test_le_seuil_est_le_plus_petit_score_dont_la_precision_atteint_90_pour_cent():
    resultats = [
        postuler(95, "go"),
        postuler(90, "go"),
        postuler(85, "go"),
        postuler(80, "no-go"),
        postuler(75, "go"),
    ]

    # À 75 : 4 go sur 5 (80 %) ; à 80 : 3 sur 4 (75 %) ; à 85 : 3 sur 3.
    assert seuil_alerte_immediate(resultats) == SeuilAlerte(seuil=85, precision=1.0, alertes=3)


def test_une_precision_d_exactement_90_pour_cent_suffit():
    resultats = [postuler(60, "no-go"), *[postuler(70 + i, "go") for i in range(9)]]

    assert seuil_alerte_immediate(resultats) == SeuilAlerte(seuil=60, precision=0.9, alertes=10)


def test_les_offres_a_egalite_de_score_franchissent_le_seuil_ensemble():
    resultats = [postuler(90, "go"), offre("n", "no-go", verdict="postuler", score=90)]

    # À 90, l'une des deux Offres ne passe pas sans l'autre : 1 go sur 2.
    assert seuil_alerte_immediate(resultats) is None


def test_seuls_les_postuler_non_elimines_peuvent_declencher_une_alerte():
    resultats = [
        offre("a", "go", verdict="postuler_sous_condition", score=99),
        offre("b", "go", verdict="postuler", score=98, elimination="texte_complet"),
        offre("c", "go", verdict="passer", score=97),
        postuler(60, "go"),
    ]

    assert seuil_alerte_immediate(resultats) == SeuilAlerte(seuil=60, precision=1.0, alertes=1)


def test_le_seuil_est_introuvable_sans_postuler_ou_quand_aucun_score_n_atteint_90_pour_cent():
    assert seuil_alerte_immediate([]) is None
    assert seuil_alerte_immediate([offre("a", "go", verdict="passer", score=10)]) is None
    assert seuil_alerte_immediate([postuler(90, "no-go"), postuler(80, "go")]) is None


def test_l_hygiene_compte_les_drapeaux_les_citations_introuvables_le_cout_et_la_latence():
    resultats = [
        offre(
            "a",
            "go",
            verdict="postuler",
            score=80,
            drapeau_incoherence=True,
            citations=4,
            citations_introuvables=1,
            cout=Decimal("0.02"),
            latence_ms=2000,
        ),
        offre(
            "b",
            "no-go",
            verdict="passer",
            score=20,
            citations=6,
            citations_introuvables=1,
            cout=Decimal("0.04"),
            latence_ms=4000,
        ),
        # Éliminée au Pré-tri : pas d'Adéquation complète, donc ni drapeau ni citations ; son
        # coût (un seul appel) et sa latence comptent quand même par Offre.
        offre("c", "no-go", elimination="pre_tri", cout=Decimal("0.00"), latence_ms=600),
        offre("d", "go", verdict="postuler", score=70),  # coût inconnu (rejeu) : ni coût ni latence
    ]

    m = calculer_metriques(resultats)

    assert m.taux_drapeau == 1 / 3  # 1 drapeau sur les 3 Adéquations complètes
    assert m.taux_citations_introuvables == 0.2  # 2 sur 10 citations
    assert m.cout_moyen == Decimal("0.02")  # (0,02 + 0,04 + 0) / 3 Offres au coût connu
    assert m.latence_moyenne_ms == 2200  # (2000 + 4000 + 600) / 3


def test_le_cout_du_pre_tri_est_la_moyenne_sur_toutes_les_offres_passees_au_pre_tri():
    resultats = [
        offre("a", "go", verdict="postuler", score=90, cout_pre_tri=Decimal("0.001")),
        offre("b", "no-go", elimination="pre_tri", cout_pre_tri=Decimal("0.003")),
        # Sans texte complet : hors des autres métriques, mais son Pré-tri a été payé.
        offre(
            "c", "go", elimination="pre_tri", sans_texte_complet=True, cout_pre_tri=Decimal("0.005")
        ),
        offre("d", "go", verdict="passer", score=10),  # coût inconnu (rejeu) : sauté
    ]

    m = calculer_metriques(resultats)

    assert m.cout_pre_tri_moyen == Decimal("0.003")  # (0,001 + 0,003 + 0,005) / 3
    assert m.taux_no_go_elimines_pre_tri == 1.0  # la seule no-go mesurée est éliminée
    assert m.taux_no_go_eliminatoires_elimines_pre_tri is None  # aucun motif éliminatoire


def test_sans_cout_de_pre_tri_connu_le_cout_du_pre_tri_est_indefini():
    assert (
        calculer_metriques([offre("a", "go", verdict="passer", score=1)]).cout_pre_tri_moyen is None
    )


def test_une_campagne_sans_citation_ni_cout_donne_des_taux_indefinis():
    m = calculer_metriques([offre("a", "go", verdict="passer", score=10)])

    assert m.taux_citations_introuvables is None
    assert m.cout_moyen is None
    assert m.latence_moyenne_ms is None


def test_les_offres_sans_texte_complet_sont_comptees_a_part_hors_de_toutes_les_metriques():
    resultats = [
        offre("a", "go", verdict="postuler", score=90),
        offre("b", "no-go", verdict="passer", score=10),
        offre("c", "go", verdict="passer", score=30, sans_texte_complet=True),
        offre("d", "go", elimination="pre_tri", sans_texte_complet=True),
    ]

    m = calculer_metriques(resultats)

    assert (m.offres, m.sans_texte_complet) == (2, 2)
    assert (m.go, m.no_go) == (1, 1)
    assert m.rappel_go == 1.0
    assert m.taux_fausse_elimination == 0.0
    assert m.auc == 1.0
    assert sum(m.matrice.values()) == 2


def passe(rappel: float, seuil: float | None = None, cout: str | None = None):
    """Les métriques d'une répétition où seuls ces chiffres nous intéressent."""
    offres = [offre("a", "go", verdict="passer", score=10)] * 0
    base = calculer_metriques(offres)
    return replace(
        base,
        rappel_go=rappel,
        seuil_alerte=None if seuil is None else SeuilAlerte(seuil, 1.0, 1),
        cout_moyen=None if cout is None else Decimal(cout),
    )


def test_la_dispersion_des_repetitions_donne_moyenne_ecart_type_et_etendue():
    passes = [passe(0.5), passe(0.75), passe(1.0)]

    d = dispersion_des_repetitions(passes)

    # Écart type de l'échantillon : racine de ((0,25² + 0 + 0,25²) / 2) = 0,25.
    assert d["rappel_go"] == Dispersion(moyenne=0.75, ecart_type=0.25, minimum=0.5, maximum=1.0)


def test_la_dispersion_saute_les_repetitions_sans_valeur_et_omet_les_metriques_toujours_vides():
    passes = [passe(0.5, seuil=80, cout="0.02"), passe(1.0), passe(0.5, seuil=90, cout="0.04")]

    d = dispersion_des_repetitions(passes)

    assert d["seuil_alerte"] == Dispersion(moyenne=85, ecart_type=(50**0.5), minimum=80, maximum=90)
    assert d["cout_moyen"].moyenne == 0.03
    assert "auc" not in d  # aucune répétition n'a pu la calculer


def test_une_seule_repetition_a_un_ecart_type_nul():
    assert dispersion_des_repetitions([passe(0.5)])["rappel_go"] == Dispersion(0.5, 0.0, 0.5, 0.5)


def test_les_echecs_de_sortie_sont_comptes_a_part_mais_leur_cout_compte():
    resultats = [
        offre("a", "go", verdict="postuler", score=80, cout=Decimal("0.002")),
        offre("b", "go", echec_sortie=True, cout=Decimal("0.004")),
        offre("c", "no-go", verdict="passer", score=20, cout=Decimal("0.003")),
        offre("d", "go", sans_texte_complet=True),
    ]

    m = calculer_metriques(resultats)

    # « b » n'a pas de Verdict : il ne compte ni comme go ratée ni dans aucune autre mesure.
    assert (m.offres, m.echecs_sortie, m.sans_texte_complet) == (2, 1, 1)
    assert (m.go, m.no_go) == (1, 1)
    assert m.rappel_go == 1.0
    # 1 échec sur les 3 Offres à texte complet ; ses appels ont été payés.
    assert m.taux_echec_sortie == 1 / 3
    assert m.cout_moyen == Decimal("0.003")


def test_sans_echec_le_taux_d_echec_de_sortie_est_nul():
    m = calculer_metriques([offre("a", "go", verdict="postuler", score=80)])

    assert (m.echecs_sortie, m.taux_echec_sortie) == (0, 0.0)


def test_les_offres_a_extrait_sont_mesurees_avec_les_autres_et_resumees_a_part():
    resultats = [
        offre("a", "go", verdict="postuler", score=80, alerte_immediate=True),
        offre("b", "go", verdict="postuler", score=70, partiel=True, alerte_immediate=True),
        offre("c", "go", verdict="passer", score=30, partiel=True),
        offre("d", "no-go", verdict="postuler", score=75, partiel=True, alerte_immediate=True),
        offre("e", "go", verdict="passer", score=20, sans_texte_complet=True),
    ]

    m = calculer_metriques(resultats)

    # Les extraits comptent dans les métriques comme les textes complets ; seule « e » est écartée.
    assert (m.offres, m.sans_texte_complet, m.go, m.no_go) == (4, 1, 3, 1)
    assert m.rappel_go == 2 / 3
    # Les trois extraits (b, c, d) : 1 go retenue sur 2 go ; 1 alerte sur 2 tombe sur un go.
    assert (m.partielles, m.rappel_go_partielles, m.precision_alerte_partielles) == (3, 0.5, 0.5)


def test_sans_offre_a_extrait_les_sous_metriques_sont_indefinies():
    m = calculer_metriques([offre("a", "go", verdict="postuler", score=80)])

    assert (m.partielles, m.rappel_go_partielles, m.precision_alerte_partielles) == (0, None, None)
