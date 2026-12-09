"""Le tirage à l'aveugle des Offres déjà évaluées pour le golden set (#103).

    python -m assistant_emploi.evaluation.tirage [--dry-run] [--graine N] [--pre-tri N] ...

Le premier passage en production a évalué des centaines d'Offres des Entreprises cibles avant que
Théo n'en voie une seule. Pour que la campagne d'évaluation (#69) mesure les fausses éliminations
du Pré-tri et départage les modèles, cette commande ponctuelle tire au sort, parmi ces Offres
jamais vues, de quoi remplir le golden set : chaque Offre tirée devient une Offre du golden set
d'origine `tirage`, traitée à l'aveugle comme une Offre d'alerte (`evaluation.alerte_aveugle`) mais
hors de la cible des 45, sans notification et sans retour au mode cohérence.

Le tirage est réparti par étape de la dernière Adéquation terminée (l'étape ne montre rien à
Théo) et déterministe : les candidates sont classées par un hachage de la graine et de leur
identifiant, les premières sont retenues. Une strate plus petite que son effectif donne moins
d'Offres. Aucun appel LLM ni réseau.
"""

import argparse
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, dernieres_adequations_terminees
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
from assistant_emploi.evaluation.models import Label, OffreGolden
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.suivi.models import CandidatureEnCache, OffreTriee

Strate = Literal["pre_tri", "critere_eliminatoire", "passer", "sous_condition"]

EFFECTIFS_PAR_DEFAUT: dict[Strate, int | None] = {
    "pre_tri": 12,
    "critere_eliminatoire": 10,
    "passer": 12,
    "sous_condition": None,
}
"""Les effectifs par strate ; `None` : toutes les Offres de la strate."""

GRAINE_PAR_DEFAUT = 103


@dataclass(frozen=True)
class RapportTirage:
    disponibles: dict[Strate, int]
    """Les Offres tirables de chaque strate."""
    tirees: dict[Strate, int]
    """Les Offres tirées (ou, en dry-run, qui le seraient)."""
    exclues_sans_texte_complet: int
    """Les Offres d'une strate écartées parce que leur dernière Adéquation s'est faite sur leur
    seul résumé : évaluées ainsi, elles fausseraient la campagne, et Théo ne pourrait pas les
    juger."""


def tirer_pour_le_golden_set(
    session: Session,
    horloge: Horloge,
    *,
    effectifs: dict[Strate, int | None] = EFFECTIFS_PAR_DEFAUT,
    graine: int = GRAINE_PAR_DEFAUT,
    ecrire: bool = True,
) -> RapportTirage:
    """Tire les Offres et les ajoute au golden set (sans rien écrire si `ecrire` est faux : le
    rapport dit ce qui serait tiré). L'appelant valide la session."""
    candidates, exclues = _candidates_par_strate(session)
    choisies = {
        strate: sorted(ids, key=lambda i: _rang(graine, i))[: effectifs[strate]]
        for strate, ids in candidates.items()
    }
    for ids in choisies.values() if ecrire else ():
        for offre_id in ids:
            ajouter_a_labelliser(session, offre_id, f"tirage_{offre_id}", horloge, origine="tirage")
    return RapportTirage(
        disponibles={s: len(ids) for s, ids in candidates.items()},
        tirees={s: len(ids) for s, ids in choisies.items()},
        exclues_sans_texte_complet=exclues,
    )


def _rang(graine: int, offre_id: int) -> str:
    return hashlib.sha256(f"tirage:{graine}:{offre_id}".encode()).hexdigest()


def _strate(adequation: AdequationLue) -> Strate | None:
    if adequation.etape_elimination == "pre_tri":
        return "pre_tri"
    if adequation.etape_elimination == "texte_complet":
        return "critere_eliminatoire"
    if adequation.verdict == "passer":
        return "passer"
    if adequation.verdict == "postuler_sous_condition":
        return "sous_condition"
    return None


def _candidates_par_strate(session: Session) -> tuple[dict[Strate, list[int]], int]:
    vues = (
        set(session.scalars(select(OffreTriee.offre_id)))
        | set(session.scalars(select(Label.offre_id)))
        | set(session.scalars(select(OffreGolden.offre_id)))
        | set(session.scalars(select(CandidatureEnCache.offre_id)))
    )
    offre_ids = set(session.scalars(select(Adequation.offre_id).distinct())) - vues
    par_strate: dict[Strate, list[int]] = {s: [] for s in EFFECTIFS_PAR_DEFAUT}
    exclues = 0
    for offre_id, adequation in dernieres_adequations_terminees(session, offre_ids).items():
        if (strate := _strate(adequation)) is None:
            continue
        if _sans_texte_complet(adequation):
            exclues += 1
        else:
            par_strate[strate].append(offre_id)
    return par_strate, exclues


def _sans_texte_complet(adequation: AdequationLue) -> bool:
    """L'Adéquation complète s'est faite sur le seul résumé. Une Offre éliminée au Pré-tri n'a
    pas de seconde passe : son `texte_complet` est nul sans qu'elle ait été évaluée sur un
    résumé."""
    return adequation.complete is not None and not adequation.complete.texte_complet


_LIBELLES: dict[Strate, str] = {
    "pre_tri": "éliminées au Pré-tri",
    "critere_eliminatoire": "éliminées par un Critère éliminatoire",
    "passer": "« passer »",
    "sous_condition": "« postuler sous condition »",
}
_OPTIONS: dict[Strate, str] = {
    "pre_tri": "--pre-tri",
    "critere_eliminatoire": "--critere-eliminatoire",
    "passer": "--passer",
    "sous_condition": "--sous-condition",
}


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.tirage",
        description="Tire au sort des Offres déjà évaluées pour le golden set, à l'aveugle.",
    )
    analyseur.add_argument(
        "--dry-run", action="store_true", help="n'écrit rien : affiche les effectifs par strate"
    )
    analyseur.add_argument("--graine", type=int, default=GRAINE_PAR_DEFAUT)
    for strate, option in _OPTIONS.items():
        defaut = EFFECTIFS_PAR_DEFAUT[strate]
        analyseur.add_argument(
            option,
            dest=strate,
            type=int,
            default=defaut,
            help=f"effectif des Offres {_LIBELLES[strate]} (défaut : {defaut or 'toutes'})",
        )
    return analyseur.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    engine: Engine | None = None,
    horloge: Horloge | None = None,
) -> int:
    arguments = _arguments(argv)
    effectifs: dict[Strate, int | None] = {s: getattr(arguments, s) for s in _OPTIONS}
    with Session(engine or get_engine()) as session, session.begin():
        rapport = tirer_pour_le_golden_set(
            session,
            horloge or HorlogeReelle(),
            effectifs=effectifs,
            graine=arguments.graine,
            ecrire=not arguments.dry_run,
        )
    # Que des effectifs : ni l'identité des Offres, ni leurs scores, ni leurs Verdicts.
    for strate, libelle in _LIBELLES.items():
        print(f"{rapport.tirees[strate]} {libelle} sur {rapport.disponibles[strate]}")
    nb = rapport.exclues_sans_texte_complet
    print(
        f"{nb} {'Offres exclues' if nb > 1 else 'Offre exclue'} : "
        "évaluée sur son seul résumé, sans texte complet."
    )
    total = sum(rapport.tirees.values())
    if arguments.dry_run:
        print(f"dry-run : {total} Offres seraient tirées, rien n'est écrit.")
    else:
        print(
            f"{total} Offres tirées, à labelliser à l'aveugle dans le Tri "
            f"(graine {arguments.graine})."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
