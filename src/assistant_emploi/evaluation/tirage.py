"""Le tirage à l'aveugle des Offres déjà évaluées pour le golden set (#103).

    python -m assistant_emploi.evaluation.tirage [--dry-run] [--force] [--graine N] [--pre-tri N]

Le premier passage en production a évalué des centaines d'Offres des Entreprises cibles avant que
l'utilisateur n'en voie une seule. Pour que la campagne d'évaluation (#69) mesure les fausses
éliminations du Pré-tri et départage les modèles, cette commande ponctuelle tire au sort, parmi ces
Offres jamais vues, de quoi remplir le golden set : chaque Offre tirée devient une Offre du golden
set d'origine `tirage` (une Offre de tirage à l'aveugle), traitée à l'aveugle comme une Offre
d'alerte (`evaluation.alerte_aveugle`) mais hors de la cible des 45, sans notification et sans
retour au mode cohérence.

Le tirage est réparti par étape de la dernière Adéquation terminée (l'étape ne montre rien à
l'utilisateur) et déterministe : les candidates sont classées par un hachage de la graine et de leur
identifiant, les premières sont retenues. Une strate plus petite que son effectif donne moins
d'Offres. Ne sont tirables que les Offres ni triées, ni labellisées, ni déjà au golden set, dont
un texte est connu, dont l'Adéquation ne s'est pas faite sur le seul résumé et dont aucune
Alerte immédiate n'est partie (son titre dit le score). La commande refuse
de tirer à nouveau tant que des Offres de tirage existent (`--force` pour passer outre ; le
dry-run ne refuse pas, il le signale). Aucun appel LLM ni réseau.
"""

import argparse
import hashlib
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from assistant_emploi import models  # noqa: F401  (toutes les tables : commande lancée seule)
from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, dernieres_adequations_terminees
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.alerte_aveugle import est_d_origine
from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
from assistant_emploi.evaluation.models import Label, OffreGolden
from assistant_emploi.horloge import Horloge, HorlogeReelle, HorlogeReglable
from assistant_emploi.suivi.models import CandidatureEnCache, OffreTriee

Strate = Literal["pre_tri", "critere_eliminatoire", "passer", "sous_condition", "postuler"]


@dataclass(frozen=True)
class _DefinitionDeStrate:
    nom: Strate
    option: str
    """L'option de la commande qui règle son effectif."""
    libelle: str
    effectif: int | None
    """L'effectif par défaut ; `None` : toutes les Offres de la strate."""


STRATES = (
    _DefinitionDeStrate("pre_tri", "--pre-tri", "éliminées au Pré-tri", 12),
    _DefinitionDeStrate(
        "critere_eliminatoire",
        "--critere-eliminatoire",
        "éliminées par un Critère éliminatoire",
        10,
    ),
    _DefinitionDeStrate("passer", "--passer", "« passer »", 12),
    _DefinitionDeStrate("sous_condition", "--sous-condition", "« postuler sous condition »", None),
    _DefinitionDeStrate("postuler", "--postuler", "« postuler »", 8),
)
"""Les strates du tirage, par étape de la dernière Adéquation : la 5e sert la précision de l'Alerte
immédiate et l'AUC du score à la campagne #69."""

EFFECTIFS_PAR_DEFAUT: dict[Strate, int | None] = {s.nom: s.effectif for s in STRATES}

GRAINE_PAR_DEFAUT = 103


class TirageDejaFait(Exception):
    """Des Offres de tirage existent déjà : un second tirage les ajouterait aux premières."""

    def __init__(self, nombre: int) -> None:
        super().__init__(nombre)
        self.nombre = nombre


@dataclass(frozen=True)
class RapportTirage:
    disponibles: dict[Strate, int]
    """Les Offres tirables de chaque strate."""
    tirees: dict[Strate, int]
    """Les Offres tirées (ou, en dry-run, qui le seraient)."""
    exclues_sans_texte_complet: int
    """Les Offres d'une strate écartées faute de texte : leur Adéquation s'est faite sur leur seul
    résumé, ou aucun texte n'est connu (une Offre LinkedIn éliminée au Pré-tri arrive avec son
    résumé, ce qui trahirait sa strate). L'utilisateur ne pourrait pas les juger. Un extrait
    d'alerte (texte partiel) est un texte : ces Offres restent tirables, dans toutes les strates."""
    exclues_deja_alertees: int
    """Les Offres d'une strate écartées parce qu'une Alerte immédiate (dont le titre dit le score)
    est déjà partie pour l'une de leurs Adéquations : l'utilisateur en a vu le score."""
    deja_tirees: int
    """Les Offres de tirage déjà au golden set avant ce tirage."""


def tirer_pour_le_golden_set(
    session: Session,
    horloge: Horloge,
    *,
    effectifs: dict[Strate, int | None] = EFFECTIFS_PAR_DEFAUT,
    graine: int = GRAINE_PAR_DEFAUT,
    ecrire: bool = True,
    forcer: bool = False,
) -> RapportTirage:
    """Tire les Offres et les ajoute au golden set (sans rien écrire si `ecrire` est faux : le
    rapport dit ce qui serait tiré). Lève `TirageDejaFait` si des Offres de tirage existent déjà,
    sauf avec `forcer` ou sans écrire. L'appelant valide la session."""
    deja = session.scalar(
        select(func.count()).select_from(OffreGolden).where(OffreGolden.origine == "tirage")
    )
    if deja and ecrire and not forcer:
        raise TirageDejaFait(deja)
    candidates, exclues, alertees = _candidates_par_strate(session)
    choisies = {
        strate: sorted(ids, key=lambda i: _rang(graine, i))[: effectifs[strate]]
        for strate, ids in candidates.items()
    }
    # Un seul instant pour tout le tirage : la pile de l'onglet Labels est ordonnée par date
    # d'ajout puis par identifiant, et l'ordre de tirage (strate par strate) trahirait la strate.
    instant = HorlogeReglable(horloge.maintenant())
    for ids in choisies.values() if ecrire else ():
        for offre_id in ids:
            ajouter_a_labelliser(session, offre_id, f"tirage_{offre_id}", instant, origine="tirage")
    return RapportTirage(
        disponibles={s: len(ids) for s, ids in candidates.items()},
        tirees={s: len(ids) for s, ids in choisies.items()},
        exclues_sans_texte_complet=exclues,
        exclues_deja_alertees=alertees,
        deja_tirees=deja or 0,
    )


def est_un_tirage(session: Session, offre_id: int) -> bool:
    """L'Offre est une Offre de tirage à l'aveugle, dévoilée ou non : jamais de notification."""
    return est_d_origine(session, offre_id, "tirage")


def offres_tirage(session: Session) -> set[int]:
    """Les Offres de tirage à l'aveugle, dévoilées ou non."""
    return set(session.scalars(select(OffreGolden.offre_id).where(OffreGolden.origine == "tirage")))


def _rang(graine: int, offre_id: int) -> str:
    return hashlib.sha256(f"tirage:{graine}:{offre_id}".encode()).hexdigest()


def _strate(adequation: AdequationLue) -> Strate | None:
    if adequation.etape_elimination == "pre_tri":
        return "pre_tri"
    if adequation.etape_elimination == "texte_complet":
        return "critere_eliminatoire"
    return {
        "passer": "passer",
        "postuler_sous_condition": "sous_condition",
        "postuler": "postuler",
    }.get(adequation.verdict or "")


def _candidates_par_strate(session: Session) -> tuple[dict[Strate, list[int]], int, int]:
    vues = (
        set(session.scalars(select(OffreTriee.offre_id)))
        | set(session.scalars(select(Label.offre_id)))
        | set(session.scalars(select(OffreGolden.offre_id)))
        | set(session.scalars(select(CandidatureEnCache.offre_id)))
    )
    offre_ids = set(session.scalars(select(Adequation.offre_id).distinct())) - vues
    # Toute Adéquation, pas la dernière seule : l'Alerte est partie avec celle d'alors.
    alertees = set(
        session.scalars(
            select(Adequation.offre_id).where(Adequation.alerte_envoyee_le.is_not(None))
        )
    )
    offres = list(session.scalars(select(OffreCanonique).where(OffreCanonique.id.in_(offre_ids))))
    sans_texte = {o.id for o in offres if o.texte_de_l_offre is None}
    # Un extrait compte comme un texte, partiel : la même règle pour toutes les strates, sinon sa
    # présence trahirait celle de l'Offre (éliminée au Pré-tri ou non).
    partiels = {o.id for o in offres if (t := o.texte_de_l_offre) and t.partiel}
    par_strate: dict[Strate, list[int]] = {s.nom: [] for s in STRATES}
    exclues = deja_alertees = 0
    for offre_id, adequation in dernieres_adequations_terminees(session, offre_ids).items():
        if (strate := _strate(adequation)) is None:
            continue
        if offre_id in alertees:
            deja_alertees += 1
        elif offre_id in sans_texte or (
            _sans_texte_complet(adequation) and offre_id not in partiels
        ):
            exclues += 1
        else:
            par_strate[strate].append(offre_id)
    return par_strate, exclues, deja_alertees


def _sans_texte_complet(adequation: AdequationLue) -> bool:
    """L'Adéquation complète s'est faite sur le seul résumé (ou sur un extrait : l'appelant écarte
    ce cas). Une Offre éliminée au Pré-tri n'a pas de seconde passe : son `texte_complet` est nul
    sans qu'elle ait été évaluée sur un résumé (son texte connu est alors vérifié à part)."""
    return adequation.complete is not None and not adequation.complete.texte_complet


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.tirage",
        description="Tire au sort des Offres déjà évaluées pour le golden set, à l'aveugle.",
    )
    analyseur.add_argument(
        "--dry-run", action="store_true", help="n'écrit rien : affiche les effectifs par strate"
    )
    analyseur.add_argument(
        "--force", action="store_true", help="tire même si des Offres de tirage existent déjà"
    )
    analyseur.add_argument("--graine", type=int, default=GRAINE_PAR_DEFAUT)
    for strate in STRATES:
        analyseur.add_argument(
            strate.option,
            dest=strate.nom,
            type=int,
            default=strate.effectif,
            help=f"effectif des Offres {strate.libelle} (défaut : {strate.effectif or 'toutes'})",
        )
    return analyseur.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    engine: Engine | None = None,
    horloge: Horloge | None = None,
) -> int:
    arguments = _arguments(argv)
    effectifs: dict[Strate, int | None] = {s.nom: getattr(arguments, s.nom) for s in STRATES}
    try:
        with Session(engine or get_engine()) as session, session.begin():
            rapport = tirer_pour_le_golden_set(
                session,
                horloge or HorlogeReelle(),
                effectifs=effectifs,
                graine=arguments.graine,
                ecrire=not arguments.dry_run,
                forcer=arguments.force,
            )
    except TirageDejaFait as deja:
        print(
            f"Refusé : {deja.nombre} Offres de tirage sont déjà au golden set. "
            "Relancer avec --force pour en tirer d'autres.",
            file=sys.stderr,
        )
        return 1
    # Que des effectifs : ni l'identité des Offres, ni leurs scores, ni leurs Verdicts.
    for strate in STRATES:
        print(
            f"{rapport.tirees[strate.nom]} {strate.libelle} sur {rapport.disponibles[strate.nom]}"
        )
    nb = rapport.exclues_sans_texte_complet
    print(
        f"{nb} {'Offres exclues' if nb > 1 else 'Offre exclue'} : "
        "évaluée sur son seul résumé, ou sans texte connu."
    )
    nb = rapport.exclues_deja_alertees
    print(
        f"{nb} {'Offres exclues' if nb > 1 else 'Offre exclue'} : "
        "son Alerte immédiate est déjà partie."
    )
    total = sum(rapport.tirees.values())
    if arguments.dry_run:
        print(f"dry-run : {total} Offres seraient tirées, rien n'est écrit.")
        if rapport.deja_tirees:
            print(
                f"{rapport.deja_tirees} Offres de tirage sont déjà au golden set : "
                "un vrai tirage serait refusé sans --force."
            )
    else:
        print(
            f"{total} Offres tirées, à labelliser à l'aveugle dans le Tri "
            f"(graine {arguments.graine})."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
