"""La distance d'édition (#14, #114) : combien l'utilisateur a retouché de ce que l'agent avait
écrit, et les scores que la Relecture en tire pour Langfuse."""

import re

from assistant_emploi.depot.fichiers import Brouillons
from assistant_emploi.llm.ports import Score
from assistant_emploi.redaction.dossier import DossierLu
from assistant_emploi.redaction.latex import macros_de, texte_brut

_JETON = re.compile(r"\w+|[^\w\s]")


def jetons(valeur: str) -> list[str]:
    """Le texte lu d'une valeur de macro, en mots et en signes de ponctuation (un jeton chacun) :
    sans la mise en forme LaTeX (`~`, `\\textbf{…}`, accolades), les caractères échappés rendus
    à eux-mêmes, l'apostrophe typographique ramenée à l'apostrophe droite."""
    return _JETON.findall(texte_brut(valeur).replace("’", "'"))


def distance_d_edition(avant: str, apres: str) -> tuple[int, int]:
    """La distance d'édition entre deux textes : le nombre minimal de jetons (mots et signes de
    ponctuation, `jetons`) à ajouter, retirer ou remplacer (Levenshtein), et la longueur de
    référence (le plus long des deux, en jetons). Leur rapport, entre 0 (identiques) et 1, est la
    distance normalisée ; rendus séparément, ils s'agrègent sans biais entre textes de longueurs
    différentes. Une mise en forme seule ne compte pas."""
    a, b = jetons(avant), jetons(apres)
    ligne = list(range(len(b) + 1))
    for i, jeton_a in enumerate(a, start=1):
        precedente, ligne[0] = ligne[0], i
        for j, jeton_b in enumerate(b, start=1):
            precedente, ligne[j] = (
                ligne[j],
                min(ligne[j] + 1, ligne[j - 1] + 1, precedente + (jeton_a != jeton_b)),
            )
    return ligne[-1], max(len(a), len(b))


def scores_de_relecture(lu: DossierLu, brouillons: Brouillons) -> list[Score]:
    """Les scores du Dossier à sa sortie de la Relecture.

    - `distance_edition_motivation`, `distance_edition_cvaccroche` et `distance_edition`
      (agrégée : somme des distances sur somme des longueurs de référence, donc pondérée par la
      taille des textes) : le texte final contre `premier_jet`, la dernière version de l'agent.
      Ils vont sur la trace du run qui l'a rédigée (`lu.trace`, remplacée à chaque Tour de
      relecture). Une macro sans référence ou sans texte n'est pas notée.
    - `tours_de_relecture` : le nombre de Tours, sur la trace de la génération initiale (celle
      du premier tour, qui garde la trace du run qu'il a relu ; sans tour, `lu.trace`), pour
      juger le prompt de génération. Sans trace exportée, il n'est pas noté.
    """
    finales = {
        nom: valeur
        for brouillon in (brouillons.lettre, brouillons.cv)
        if brouillon is not None
        for nom, valeur in macros_de(brouillon.tex).items()
    }
    scores: list[Score] = []
    initiale = lu.tours[0].trace if lu.tours else lu.trace
    if initiale:
        scores.append(Score(initiale, "tours_de_relecture", len(lu.tours)))
    if not lu.trace:
        return scores
    mesures = []
    for macro in ("motivation", "cvaccroche"):
        reference = getattr(lu.premier_jet, macro, None)
        if reference is None or macro not in finales:
            continue
        distance, longueur = distance_d_edition(reference, finales[macro])
        mesures.append((distance, longueur))
        scores.append(
            Score(lu.trace, f"distance_edition_{macro}", distance / longueur if longueur else 0.0)
        )
    if mesures:
        total = sum(longueur for _, longueur in mesures)
        scores.append(
            Score(
                lu.trace,
                "distance_edition",
                sum(d for d, _ in mesures) / total if total else 0.0,
            )
        )
    return scores
