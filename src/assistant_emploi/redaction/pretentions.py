"""Les prétentions salariales proposées pour une Offre (#62), sans LLM : calées sur la fourchette
que l'Offre annonce, jamais sous le plancher d'`attentes.yaml`, avec leur justification. Théo
les modifie dans la vue du formulaire ; la proposition, elle, se recalcule à chaque lecture.
"""

import re

from pydantic import BaseModel, ConfigDict

from assistant_emploi.depot.fichiers import Pretentions

ANNUEL_MIN = 15_000
ANNUEL_MAX = 300_000
"""Une fourchette hors de ces bornes n'est pas un salaire annuel brut (mensuel, TJM…)."""

_NOMBRE = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?!\d)|\d+(?:[.,]\d+)?"
_MONNAIE = r"(?:€|eur(?:os?)?\b)"


def _montant_brut(i: int) -> str:
    return (
        rf"(?P<prefixe{i}>€\s*)?(?P<n{i}>{_NOMBRE})\s*(?P<k{i}>[kK](?![a-zA-Z]))?\s*"
        rf"(?P<monnaie{i}>{_MONNAIE})?"
    )


_FOURCHETTE = re.compile(
    _montant_brut(1) + r"\s*(?:-|–|—|à|to|et|and)\s*" + _montant_brut(2), re.IGNORECASE
)
_HORS_ANNUEL = re.compile(
    r"^\W{0,3}(?:brut\s+|bruts\s+|gross\s+)?(?:/|par\s+|per\s+|a\s+)?"
    r"(?:mois|month|jour|day|heure|hour|mensuel|journalier)",
    re.IGNORECASE,
)
_TJM = re.compile(r"\b(?:TJM|taux journalier|daily rate)\b", re.IGNORECASE)


class Fourchette(BaseModel):
    """La fourchette de salaire annuel brut annoncée par l'Offre, en euros."""

    model_config = ConfigDict(frozen=True)

    bas: int
    haut: int


class PropositionPretentions(BaseModel):
    model_config = ConfigDict(frozen=True)

    montant: int
    """En euros bruts annuels."""
    justification: str
    fourchette: Fourchette | None


def fourchette_annoncee(texte: str) -> Fourchette | None:
    """La première fourchette de salaire annuel en euros du texte de l'Offre, ou `None`.

    Une fourchette doit porter une marque monétaire (`€`, `EUR`, `euros`, ou `k`) ; une
    fourchette mensuelle, journalière (TJM) ou hors des bornes d'un salaire annuel est ignorée.
    """
    for trouve in _FOURCHETTE.finditer(texte):
        milliers = bool(trouve["k1"] or trouve["k2"])
        monetaire = milliers or any(
            trouve[g] for g in ("prefixe1", "prefixe2", "monnaie1", "monnaie2")
        )
        if not monetaire:
            continue
        avant = texte[max(trouve.start() - 40, 0) : trouve.start()]
        if _TJM.search(avant) or _HORS_ANNUEL.match(texte[trouve.end() :]):
            continue
        bas, haut = (_montant(trouve[f"n{i}"], milliers) for i in (1, 2))
        if ANNUEL_MIN <= bas <= haut <= ANNUEL_MAX:
            return Fourchette(bas=bas, haut=haut)
    return None


def _montant(nombre: str, milliers: bool) -> int:
    if re.fullmatch(r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+", nombre):
        valeur = float(re.sub(r"\D", "", nombre))
    else:
        valeur = float(nombre.replace(",", "."))
    if milliers or valeur < 1000:
        valeur *= 1000
    return round(valeur)


def proposer_pretentions(
    attentes: Pretentions, fourchette: Fourchette | None
) -> PropositionPretentions:
    """La cible d'`attentes.yaml`, ramenée dans la fourchette annoncée s'il y en a une, et
    jamais sous le plancher."""
    cible, plancher = attentes.cible, attentes.plancher
    if fourchette is None:
        return PropositionPretentions(
            montant=max(cible, plancher),
            justification=f"Aucune fourchette annoncée : la cible ({_euros(cible)}).",
            fourchette=None,
        )
    annoncee = f"la fourchette annoncée ({_euros(fourchette.bas)} à {_euros(fourchette.haut)})"
    if fourchette.haut < plancher:
        montant = plancher
        justification = (
            f"{annoncee.capitalize()} plafonne sous le plancher : le plancher "
            f"({_euros(plancher)}), à défendre ou à décliner."
        )
    elif cible < fourchette.bas:
        montant = fourchette.bas
        justification = f"La cible ({_euros(cible)}) est sous {annoncee} : son bas."
    elif cible > fourchette.haut:
        montant = fourchette.haut
        justification = f"La cible ({_euros(cible)}) dépasse {annoncee} : son haut."
    else:
        montant = cible
        justification = f"La cible ({_euros(cible)}) est dans {annoncee}."
    return PropositionPretentions(
        montant=max(montant, plancher), justification=justification, fourchette=fourchette
    )


def _euros(montant: int) -> str:
    return f"{montant:,} €".replace(",", " ")
