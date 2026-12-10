"""Le rapport texte d'une campagne : les métriques d'une passe, ou la variance d'une configuration
du bake-off sur ses répétitions. Nombres à la française (virgule décimale)."""

from collections.abc import Callable
from decimal import Decimal

from assistant_emploi.evaluation.campagne import Marqueurs, ResultatConfiguration
from assistant_emploi.evaluation.metriques import (
    PRECISION_ALERTE_VISEE,
    Dispersion,
    Metriques,
)


def _nombre(valeur: float, decimales: int) -> str:
    return f"{valeur:.{decimales}f}".replace(".", ",")


def _pct(valeur: float | None) -> str:
    return "indéfini" if valeur is None else f"{_nombre(valeur * 100, 1)} %"


def rapport_passe(m: Metriques, marqueurs: Marqueurs) -> str:
    """Les métriques d'une passe, dans l'ordre du Protocole (#9)."""
    cible = f"{PRECISION_ALERTE_VISEE:.0%}"
    lignes = [
        f"Prompts : pre_tri {marqueurs.version_prompt_pre_tri},"
        f" adequation_complete {marqueurs.version_prompt_complete}",
        f"Modèles : triage {marqueurs.modele_triage}, Adéquation {marqueurs.modele_complete}",
        f"Effort de raisonnement : {marqueurs.effort}",
        f"{m.offres} Offres mesurées, {m.sans_texte_complet} sans texte complet (comptées à part)",
        f"Labels : {m.go} go, {m.no_go} no-go",
        "",
        f"Fausse élimination du Pré-tri : {_pct(m.taux_fausse_elimination)}",
        f"Rappel sur go : {_pct(m.rappel_go)}",
        f"Précision de l'Alerte immédiate : {_pct(m.precision_alerte)}",
        f"AUC du score : {'indéfini' if m.auc is None else _nombre(m.auc, 2)}",
        f"Drapeau d'incohérence : {_pct(m.taux_drapeau)}",
        f"Citations introuvables : {_pct(m.taux_citations_introuvables)}",
        f"Coût par Offre : {_cout(m.cout_moyen)}",
        f"Latence par Offre : {_latence(m.latence_moyenne_ms)}",
        "",
        "Matrice Label × Verdict (postuler / à condition / passer / éliminée)",
    ]
    for label in ("go", "no-go"):
        cases = " / ".join(
            str(m.matrice[(label, colonne)])
            for colonne in ("postuler", "postuler_sous_condition", "passer", "eliminee")
        )
        lignes.append(f"  {label} : {cases}")
    lignes.append("")
    if m.seuil_alerte is None:
        lignes.append(
            f"Seuil de l'Alerte immédiate : introuvable (aucun score n'atteint {cible} de"
            " précision) : ne pas déclencher d'Alerte immédiate sur ce golden set"
        )
    else:
        seuil = m.seuil_alerte
        lignes.append(
            f"Seuil de l'Alerte immédiate : {_nombre(seuil.seuil, 1)}"
            f" (précision {_pct(seuil.precision)}, {seuil.alertes} alertes)"
            " : à reporter à la main dans attentes.yaml (seuil_alerte_immediate)"
        )
    return "\n".join(lignes)


def _cout(cout: Decimal | None) -> str:
    return "inconnu" if cout is None else f"{_nombre(float(cout), 5)} $"


def _latence(ms: float | None) -> str:
    return "inconnue" if ms is None else f"{_nombre(ms, 0)} ms"


def rapport_configuration(resultat: ResultatConfiguration) -> str:
    """La moyenne, l'écart type et l'étendue de chaque métrique sur les répétitions."""
    configuration = resultat.configuration
    dispersion = resultat.dispersion
    n = len(resultat.passes)
    lignes = [
        f"Configuration {configuration.modele_triage}, effort {configuration.effort} :"
        f" {n} répétitions"
    ]
    for libelle, nom, formater in _LIGNES:
        if nom in dispersion:
            lignes.append(f"  {libelle} : {_dispersion(dispersion[nom], formater)}")
    return "\n".join(lignes)


def _pourcentage(valeur: float, ecart_type: bool = False) -> str:
    return _nombre(valeur * 100, 1) if ecart_type else f"{_nombre(valeur * 100, 1)} %"


Formateur = Callable[[float, bool], str]


def _points(decimales: int, unite: str = "") -> Formateur:
    def formater(valeur: float, ecart_type: bool = False) -> str:
        return _nombre(valeur, decimales) + ("" if ecart_type else unite)

    return formater


_LIGNES: list[tuple[str, str, Formateur]] = [
    ("Fausse élimination du Pré-tri", "taux_fausse_elimination", _pourcentage),
    ("Rappel sur go", "rappel_go", _pourcentage),
    ("Précision de l'Alerte immédiate", "precision_alerte", _pourcentage),
    ("AUC du score", "auc", _points(2)),
    ("Seuil de l'Alerte immédiate", "seuil_alerte", _points(1)),
    ("Drapeau d'incohérence", "taux_drapeau", _pourcentage),
    ("Citations introuvables", "taux_citations_introuvables", _pourcentage),
    ("Coût par Offre", "cout_moyen", _points(5, " $")),
    ("Latence par Offre", "latence_moyenne_ms", _points(0, " ms")),
]


def _dispersion(d: Dispersion, formater: Formateur) -> str:
    return (
        f"{formater(d.moyenne, False)} ± {formater(d.ecart_type, True)}"
        f" (de {formater(d.minimum, False)} à {formater(d.maximum, False)})"
    )
