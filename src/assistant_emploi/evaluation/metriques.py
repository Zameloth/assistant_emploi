"""Les métriques du Protocole d'évaluation du matching (#9) : des fonctions pures.

Chaque fonction prend les `ResultatOffre` d'une campagne (un par Offre du golden set) et rend un
nombre, ou `None` quand son dénominateur est vide (aucune go, aucune Alerte immédiate…) : un
taux indéfini n'est pas un taux nul.
"""

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from assistant_emploi.adequation.models import EtapeElimination
from assistant_emploi.adequation.score import Verdict
from assistant_emploi.depot.fichiers import LabelGolden


@dataclass(frozen=True)
class ResultatOffre:
    """Ce que la campagne a mesuré sur une Offre du golden set : son Label et ce que le
    pipeline d'Adéquation en a fait."""

    id: str
    label: LabelGolden
    sans_texte_complet: bool = False
    """L'Offre n'a que son résumé (#105) : comptée à part, hors de toutes les métriques."""
    partiel: bool = False
    """Le texte du golden set n'est qu'un extrait d'alerte (#109) : l'Offre est mesurée comme les
    autres (la production l'évalue ainsi), et résumée à part (`Metriques.partielles`)."""
    echec_sortie: bool = False
    """Le modèle a rendu une sortie que le schéma refuse, même relancé : l'Offre n'a pas
    d'Adéquation. Comptée à part, hors des métriques de qualité ; son coût compte."""
    motif_eliminatoire: bool = False
    """Le Label no-go a pour motif un Critère éliminatoire (`Label.eliminee`) : l'Offre que le
    Pré-tri devrait éliminer."""
    elimination: EtapeElimination | None = None
    verdict: Verdict | None = None
    """Vide pour une Offre éliminée au Pré-tri (pas d'Adéquation complète)."""
    score: float | None = None
    alerte_immediate: bool = False
    drapeau_incoherence: bool = False
    citations: int = 0
    citations_introuvables: int = 0
    cout: Decimal | None = None
    """Le coût de tous les appels de l'Offre ; vide si le fournisseur n'en donne pas (rejeu)."""
    cout_pre_tri: Decimal | None = None
    """Le coût des seuls appels du Pré-tri de l'Offre ; vide si le fournisseur n'en donne pas."""
    latence_ms: int | None = None
    trace_id: str | None = None
    """La trace Langfuse de l'Offre (32 chiffres hexadécimaux) ; vide sans traces exportées."""
    span_racine_id: str | None = None
    """Le span racine de la trace (16 chiffres hexadécimaux), où se posent les scores de
    l'Offre."""


def taux_fausse_elimination(resultats: Sequence[ResultatOffre]) -> float | None:
    """La part des Offres labellisées go que le Pré-tri a éliminées (cible ≈ 0)."""
    go = [r for r in resultats if r.label == "go"]
    if not go:
        return None
    return sum(r.elimination == "pre_tri" for r in go) / len(go)


def taux_no_go_elimines_pre_tri(resultats: Sequence[ResultatOffre]) -> float | None:
    """La part des Offres labellisées no-go que le Pré-tri a éliminées : ce que le Pré-tri épargne
    à l'Adéquation complète (le pendant de `taux_fausse_elimination`, cible haute)."""
    no_go = [r for r in resultats if r.label == "no-go"]
    if not no_go:
        return None
    return sum(r.elimination == "pre_tri" for r in no_go) / len(no_go)


def taux_no_go_eliminatoires_elimines_pre_tri(resultats: Sequence[ResultatOffre]) -> float | None:
    """Parmi les Offres labellisées no-go pour un Critère éliminatoire, la part que le Pré-tri a
    éliminée : ce qu'il devrait éliminer (les no-go d'autre motif ne le doivent pas)."""
    attendues = [r for r in resultats if r.label == "no-go" and r.motif_eliminatoire]
    if not attendues:
        return None
    return sum(r.elimination == "pre_tri" for r in attendues) / len(attendues)


ColonneVerdict = Literal["postuler", "postuler_sous_condition", "passer", "eliminee"]
COLONNES: tuple[ColonneVerdict, ...] = ("postuler", "postuler_sous_condition", "passer", "eliminee")
"""Les trois Verdicts, plus « éliminée » : une Offre écartée par un Critère éliminatoire (au
Pré-tri ou sur le texte complet) n'arrive jamais au Digest, quel que soit son Verdict."""

_VERDICTS_RETENUS = ("postuler", "postuler_sous_condition")
"""« À condition » compte comme go : ces Offres arrivent dans le Digest (#9)."""


def _colonne(resultat: ResultatOffre) -> ColonneVerdict:
    if resultat.elimination is not None or resultat.verdict is None:
        return "eliminee"
    return resultat.verdict


def matrice_de_confusion(
    resultats: Sequence[ResultatOffre],
) -> dict[tuple[LabelGolden, ColonneVerdict], int]:
    """Les effectifs de chaque case Label × Verdict ; toutes les cases sont présentes."""
    matrice: dict[tuple[LabelGolden, ColonneVerdict], int] = {
        (label, colonne): 0 for label in ("go", "no-go") for colonne in COLONNES
    }
    for resultat in resultats:
        matrice[(resultat.label, _colonne(resultat))] += 1
    return matrice


def rappel_go(resultats: Sequence[ResultatOffre]) -> float | None:
    """La part des Offres labellisées go qui arrivent au Digest : Verdict « postuler » ou
    « à condition », et non éliminées."""
    go = [r for r in resultats if r.label == "go"]
    if not go:
        return None
    return sum(_colonne(r) in _VERDICTS_RETENUS for r in go) / len(go)


def precision_alerte(resultats: Sequence[ResultatOffre]) -> float | None:
    """La part des Alertes immédiates déclenchées sur une Offre labellisée go."""
    alertes = [r for r in resultats if r.alerte_immediate]
    if not alertes:
        return None
    return sum(r.label == "go" for r in alertes) / len(alertes)


def auc_du_score(resultats: Sequence[ResultatOffre]) -> float | None:
    """La probabilité qu'une Offre go ait un meilleur score qu'une no-go (le Digest est trié par
    score). Une égalité compte pour une demi-paire. Les Offres sans score (éliminées au Pré-tri,
    sans Adéquation complète) n'entrent pas dans le classement."""
    go = [r.score for r in resultats if r.label == "go" and r.score is not None]
    no_go = [r.score for r in resultats if r.label == "no-go" and r.score is not None]
    if not go or not no_go:
        return None
    points = sum(1.0 if g > n else 0.5 if g == n else 0.0 for g in go for n in no_go)
    return points / (len(go) * len(no_go))


PRECISION_ALERTE_VISEE = 0.9
"""La précision que l'Alerte immédiate doit atteindre (#9) : une alerte ratée tombe de toute
façon dans le Digest, une fausse alerte dérange pour rien."""


@dataclass(frozen=True)
class SeuilAlerte:
    seuil: float
    """À reporter à la main dans `seuil_alerte_immediate` d'`attentes.yaml`."""
    precision: float
    alertes: int
    """Les Offres qui auraient déclenché une Alerte immédiate à ce seuil."""


def seuil_alerte_immediate(resultats: Sequence[ResultatOffre]) -> SeuilAlerte | None:
    """Le plus petit score de Verdict « postuler » où la précision de l'Alerte immédiate (les
    Offres « postuler » non éliminées qui l'atteignent, labellisées go) est d'au moins 90 %.
    `None` si aucun score n'y arrive : mieux vaut ne pas alerter que mal alerter."""
    candidates = [
        (r.score, r.label)
        for r in resultats
        if r.verdict == "postuler" and r.elimination is None and r.score is not None
    ]
    for seuil in sorted({score for score, _ in candidates}):
        alertes = [label for score, label in candidates if score >= seuil]
        go = alertes.count("go")
        if go * 10 >= len(alertes) * 9:  # entiers : 0,9 n'est pas exact en flottant
            return SeuilAlerte(seuil=seuil, precision=go / len(alertes), alertes=len(alertes))
    return None


@dataclass(frozen=True)
class Metriques:
    """Les métriques d'une campagne (une passe du golden set dans le pipeline)."""

    offres: int
    """Les Offres mesurées (avec un texte, complet ou partiel)."""
    sans_texte_complet: int
    """Les Offres du golden set sans aucun texte, évaluées sur leur seul résumé (#105), hors de
    toutes les mesures. Un extrait d'alerte est un texte : l'Offre est mesurée."""
    partielles: int
    """Les Offres mesurées dont le texte n'est qu'un extrait (#109), comprises dans `offres`."""
    rappel_go_partielles: float | None
    """Le rappel sur go des seules Offres à extrait."""
    precision_alerte_partielles: float | None
    """La précision de l'Alerte immédiate sur les seules Offres à extrait."""
    echecs_sortie: int
    """Les Offres sans Adéquation : sortie refusée par le schéma, même relancée."""
    taux_echec_sortie: float | None
    """Les échecs de sortie parmi les Offres à texte complet : un modèle qui échoue souvent ne
    peut pas servir en production, quelles que soient ses autres métriques."""
    go: int
    no_go: int
    taux_fausse_elimination: float | None
    taux_no_go_elimines_pre_tri: float | None
    taux_no_go_eliminatoires_elimines_pre_tri: float | None
    matrice: dict[tuple[LabelGolden, ColonneVerdict], int]
    rappel_go: float | None
    precision_alerte: float | None
    auc: float | None
    seuil_alerte: SeuilAlerte | None
    taux_drapeau: float | None
    taux_citations_introuvables: float | None
    cout_moyen: Decimal | None
    cout_pre_tri_moyen: Decimal | None
    """Le coût moyen du Pré-tri par Offre, sur toutes les Offres passées au Pré-tri (y compris
    celles sans texte complet et les échecs de sortie : leur Pré-tri a été payé)."""
    latence_moyenne_ms: float | None


def calculer_metriques(resultats: Sequence[ResultatOffre]) -> Metriques:
    """Toutes les métriques du Protocole sur les Offres mesurables ; celles qui n'ont pas leur
    texte complet sont comptées à part, hors des métriques de qualité.

    Les bases diffèrent selon la métrique : la qualité (taux, rappel, AUC…) porte sur les Offres
    mesurées (texte complet, sans échec de sortie) ; les « no-go éliminées au Pré-tri » sur tous
    les no-go mesurés, et leur variante « à motif éliminatoire » sur les seuls no-go dont le Label
    a pour motif un Critère éliminatoire ; le coût et la latence par Offre sur les
    Offres à texte complet, échecs compris (leurs appels ont été payés) ; le coût du Pré-tri sur
    toutes les Offres passées au Pré-tri, y compris sans texte complet : un Pré-tri se juge sur
    tout ce qu'il a lu, et le Pré-tri est le même avec ou sans texte complet."""
    avec_texte = [r for r in resultats if not r.sans_texte_complet]
    mesurees = [r for r in avec_texte if not r.echec_sortie]
    completes = [r for r in mesurees if r.verdict is not None]
    partielles = [r for r in mesurees if r.partiel]
    citations = sum(r.citations for r in completes)
    # Le coût et la latence comptent les échecs : leurs appels ont été faits et payés.
    couts = [r.cout for r in avec_texte if r.cout is not None]
    couts_pre_tri = [r.cout_pre_tri for r in resultats if r.cout_pre_tri is not None]
    latences = [r.latence_ms for r in avec_texte if r.latence_ms is not None]
    return Metriques(
        offres=len(mesurees),
        sans_texte_complet=len(resultats) - len(avec_texte),
        partielles=len(partielles),
        rappel_go_partielles=rappel_go(partielles),
        precision_alerte_partielles=precision_alerte(partielles),
        echecs_sortie=len(avec_texte) - len(mesurees),
        taux_echec_sortie=(
            (len(avec_texte) - len(mesurees)) / len(avec_texte) if avec_texte else None
        ),
        go=sum(r.label == "go" for r in mesurees),
        no_go=sum(r.label == "no-go" for r in mesurees),
        taux_fausse_elimination=taux_fausse_elimination(mesurees),
        taux_no_go_elimines_pre_tri=taux_no_go_elimines_pre_tri(mesurees),
        taux_no_go_eliminatoires_elimines_pre_tri=taux_no_go_eliminatoires_elimines_pre_tri(
            mesurees
        ),
        matrice=matrice_de_confusion(mesurees),
        rappel_go=rappel_go(mesurees),
        precision_alerte=precision_alerte(mesurees),
        auc=auc_du_score(mesurees),
        seuil_alerte=seuil_alerte_immediate(mesurees),
        taux_drapeau=(
            sum(r.drapeau_incoherence for r in completes) / len(completes) if completes else None
        ),
        taux_citations_introuvables=(
            sum(r.citations_introuvables for r in completes) / citations if citations else None
        ),
        cout_moyen=sum(couts, Decimal(0)) / len(couts) if couts else None,
        cout_pre_tri_moyen=(
            sum(couts_pre_tri, Decimal(0)) / len(couts_pre_tri) if couts_pre_tri else None
        ),
        latence_moyenne_ms=sum(latences) / len(latences) if latences else None,
    )


Genre = Literal["pourcentage", "auc", "score", "cout", "latence"]
"""La nature d'une métrique chiffrée : le rapport en tire son format."""


@dataclass(frozen=True)
class DefinitionMetrique:
    """Une métrique chiffrée de `Metriques`, définie une seule fois : son libellé, son genre et la
    façon d'en lire la valeur. Le rapport et la dispersion entre répétitions la parcourent."""

    nom: str
    """La clé de `dispersion_des_repetitions`."""
    libelle: str
    genre: Genre
    valeur: Callable[[Metriques], float | Decimal | None]


METRIQUES = (
    DefinitionMetrique(
        "taux_echec_sortie",
        "Échecs de sortie",
        "pourcentage",
        lambda m: m.taux_echec_sortie,
    ),
    DefinitionMetrique(
        "taux_fausse_elimination",
        "Fausse élimination du Pré-tri",
        "pourcentage",
        lambda m: m.taux_fausse_elimination,
    ),
    DefinitionMetrique(
        "taux_no_go_elimines_pre_tri",
        "No-go éliminées au Pré-tri",
        "pourcentage",
        lambda m: m.taux_no_go_elimines_pre_tri,
    ),
    DefinitionMetrique(
        "taux_no_go_eliminatoires_elimines_pre_tri",
        "No-go à motif éliminatoire éliminées au Pré-tri",
        "pourcentage",
        lambda m: m.taux_no_go_eliminatoires_elimines_pre_tri,
    ),
    DefinitionMetrique("rappel_go", "Rappel sur go", "pourcentage", lambda m: m.rappel_go),
    DefinitionMetrique(
        "precision_alerte",
        "Précision de l'Alerte immédiate",
        "pourcentage",
        lambda m: m.precision_alerte,
    ),
    DefinitionMetrique("auc", "AUC du score", "auc", lambda m: m.auc),
    DefinitionMetrique(
        "taux_drapeau", "Drapeau d'incohérence", "pourcentage", lambda m: m.taux_drapeau
    ),
    DefinitionMetrique(
        "taux_citations_introuvables",
        "Citations introuvables",
        "pourcentage",
        lambda m: m.taux_citations_introuvables,
    ),
    DefinitionMetrique("cout_moyen", "Coût par Offre", "cout", lambda m: m.cout_moyen),
    DefinitionMetrique(
        "cout_pre_tri_moyen",
        "Coût du Pré-tri par Offre (toutes)",
        "cout",
        lambda m: m.cout_pre_tri_moyen,
    ),
    DefinitionMetrique(
        "latence_moyenne_ms", "Latence par Offre", "latence", lambda m: m.latence_moyenne_ms
    ),
)
SEUIL_ALERTE = DefinitionMetrique(
    "seuil_alerte",
    "Seuil de l'Alerte immédiate",
    "score",
    lambda m: m.seuil_alerte.seuil if m.seuil_alerte else None,
)
"""À part : le rapport d'une passe le détaille (précision, alertes), la dispersion le compte
comme les autres."""


@dataclass(frozen=True)
class Dispersion:
    """Une métrique sur les répétitions d'une même configuration."""

    moyenne: float
    ecart_type: float
    """De l'échantillon ; nul pour une seule répétition."""
    minimum: float
    maximum: float


def dispersion_des_repetitions(passes: Sequence[Metriques]) -> dict[str, Dispersion]:
    """La variance entre répétitions de chaque métrique chiffrée (OpenRouter retire la
    température nulle sur Sonnet et Haiku 5.5 : une même configuration ne rend pas deux fois la
    même chose, #69). Une répétition sans valeur est sautée ; une métrique qu'aucune n'a pu
    calculer est absente."""
    series = {
        d.nom: [float(v) for m in passes if (v := d.valeur(m)) is not None]
        for d in (*METRIQUES, SEUIL_ALERTE)
    }
    return {
        nom: Dispersion(
            moyenne=statistics.fmean(serie),
            ecart_type=statistics.stdev(serie) if len(serie) > 1 else 0.0,
            minimum=min(serie),
            maximum=max(serie),
        )
        for nom, serie in series.items()
        if serie
    }
