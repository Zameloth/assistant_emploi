"""Le rapport texte d'une campagne : les métriques d'une passe, ou la variance d'une configuration
du bake-off sur ses répétitions. Nombres à la française (virgule décimale). Les libellés des
métriques viennent de `metriques.METRIQUES`, une seule fois."""

from decimal import Decimal

from assistant_emploi.evaluation.campagne import Passe, ResultatConfiguration
from assistant_emploi.evaluation.metriques import (
    COLONNES,
    METRIQUES,
    PRECISION_ALERTE_VISEE,
    SEUIL_ALERTE,
    DefinitionMetrique,
    Dispersion,
    Genre,
    Metriques,
    calculer_metriques,
)


def _nombre(valeur: float, decimales: int) -> str:
    return f"{valeur:.{decimales}f}".replace(".", ",")


def _formater(genre: Genre, valeur: float | Decimal, *, ecart_type: bool = False) -> str:
    """`ecart_type` : sans unité, un écart se lit dans l'unité de la moyenne qui le précède ;
    un pourcentage s'écrit alors en points."""
    valeur = float(valeur)
    match genre:
        case "pourcentage":
            return _nombre(valeur * 100, 1) + ("" if ecart_type else " %")
        case "auc":
            return _nombre(valeur, 2)
        case "score":
            return _nombre(valeur, 1)
        case "cout":
            return _nombre(valeur, 5) + ("" if ecart_type else " $")
        case "latence":
            return _nombre(valeur, 0) + ("" if ecart_type else " ms")


def _valeur(definition: DefinitionMetrique, m: Metriques) -> str:
    valeur = definition.valeur(m)
    return "indéfini" if valeur is None else _formater(definition.genre, valeur)


def _pourcentage(valeur: float | None) -> str:
    return "indéfini" if valeur is None else _formater("pourcentage", valeur)


def rapport_passe(passe: Passe) -> str:
    """Les métriques d'une passe, dans l'ordre du Protocole (#9)."""
    m, marqueurs = calculer_metriques(passe.resultats), passe.marqueurs
    lignes = [
        f"Pré-tri : prompt {marqueurs.version_prompt_pre_tri}, modèle {marqueurs.modele_pre_tri},"
        f" effort {marqueurs.effort_pre_tri}",
        f"Adéquation complète : prompt {marqueurs.version_prompt_adequation},"
        f" modèle {marqueurs.modele_adequation}, effort {marqueurs.effort_adequation}",
        f"{m.offres} Offres mesurées, {m.sans_texte_complet} sans texte,"
        f" {m.echecs_sortie} échecs de sortie (comptés à part)",
        f"Dont {m.partielles} Offres à texte partiel (extrait d'alerte, mesurées comme les"
        f" autres) : rappel sur go {_pourcentage(m.rappel_go_partielles)}, précision de"
        f" l'Alerte immédiate {_pourcentage(m.precision_alerte_partielles)}",
        f"Labels : {m.go} go, {m.no_go} no-go",
        f"Seuil d'Alerte immédiate actuel (attentes.yaml) : "
        f"{_nombre(passe.seuil_alerte_immediate_actuel, 1)}",
        "",
        *(f"{d.libelle} : {_valeur(d, m)}" for d in METRIQUES),
        "",
        "Matrice Label × Verdict (postuler / à condition / passer / éliminée)",
    ]
    for label in ("go", "no-go"):
        cases = " / ".join(str(m.matrice[(label, colonne)]) for colonne in COLONNES)
        lignes.append(f"  {label} : {cases}")
    lignes.append("")
    if m.seuil_alerte is None:
        cible = f"{PRECISION_ALERTE_VISEE:.0%}"
        lignes.append(
            f"{SEUIL_ALERTE.libelle} : introuvable (aucun score n'atteint {cible} de"
            " précision) : ne pas déclencher d'Alerte immédiate sur ce golden set"
        )
    else:
        seuil = m.seuil_alerte
        lignes.append(
            f"{SEUIL_ALERTE.libelle} : {_valeur(SEUIL_ALERTE, m)}"
            f" (précision {_formater('pourcentage', seuil.precision)}, {seuil.alertes} alertes)"
            " : à reporter à la main dans attentes.yaml (seuil_alerte_immediate)"
        )
    return "\n".join(lignes)


def rapport_configuration(resultat: ResultatConfiguration) -> str:
    """La moyenne, l'écart type et l'étendue de chaque métrique sur les répétitions."""
    c = resultat.configuration
    dispersion = resultat.dispersion
    lignes = [
        f"Configuration Pré-tri {c.modele_pre_tri} (effort {c.effort_pre_tri}),"
        f" Adéquation complète {c.modele_adequation} (effort {c.effort_adequation}) :"
        f" {len(resultat.passes)} répétitions"
    ]
    for d in (*METRIQUES, SEUIL_ALERTE):
        if d.nom in dispersion:
            lignes.append(f"  {d.libelle} : {_dispersion(d.genre, dispersion[d.nom])}")
    return "\n".join(lignes)


def _dispersion(genre: Genre, d: Dispersion) -> str:
    return (
        f"{_formater(genre, d.moyenne)} ± {_formater(genre, d.ecart_type, ecart_type=True)}"
        f" (de {_formater(genre, d.minimum)} à {_formater(genre, d.maximum)})"
    )
