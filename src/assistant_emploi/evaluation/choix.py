"""Les Comparaisons à l'aveugle côté utilisateur (#14, #71) : la prochaine paire à juger, le choix
écrit dans le Dépôt emploi avec les versions démasquées, et le rapport de chaque série.

Les paires préparées (`evaluation.comparaison`) vivent en base ; les choix, vérité terrain de la
qualité de rédaction, vivent dans `evaluation/redaction/preferences/` du Dépôt emploi.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import ChoixDeComparaison, VersionComparee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.models import Comparaison
from assistant_emploi.horloge import Horloge

Geste = Literal["a", "b", "egalite"]


class ComparaisonInconnue(LookupError):
    """Aucune Comparaison préparée de cet identifiant."""


class ChoixDejaFait(RuntimeError):
    """Cette Comparaison a déjà son choix : les versions en ont été dévoilées."""


@dataclass(frozen=True)
class EnAttente:
    """La prochaine Comparaison à juger, et l'avancement de sa série."""

    courante: Comparaison
    faites: int
    total: int


def prochaine_comparaison(session: Session) -> EnAttente | None:
    """La plus ancienne Comparaison sans choix : une série se finit avant la suivante."""
    courante = session.scalar(
        select(Comparaison)
        .where(Comparaison.choisie_le.is_(None))
        .order_by(Comparaison.id)
        .limit(1)
    )
    if courante is None:
        return None
    total, faites = session.execute(
        select(func.count(), func.count(Comparaison.choisie_le)).where(
            Comparaison.serie == courante.serie
        )
    ).one()
    return EnAttente(courante, faites=faites, total=total)


def choisir(
    session: Session, depot: Depot, comparaison_id: int, geste: Geste, horloge: Horloge
) -> Comparaison:
    """Écrit le choix dans le Dépôt, puis marque la Comparaison faite ; l'appelant valide la
    session. Si cette validation échoue, la Comparaison revient et son choix sera réécrit. Lève
    `ComparaisonInconnue`, `ChoixDejaFait`, ou une erreur d'écriture du Dépôt."""
    comparaison = session.get(Comparaison, comparaison_id, with_for_update=True)
    if comparaison is None:
        raise ComparaisonInconnue(comparaison_id)
    if comparaison.choisie_le is not None:
        raise ChoixDejaFait(comparaison_id)
    if geste == "egalite":
        choix = "egalite"
    else:
        choix = "nouvelle" if geste == comparaison.nouvelle_en else "ancienne"
    depot.ecrire_choix_de_comparaison(
        ChoixDeComparaison(
            id=f"{comparaison.serie}-{comparaison.id}",
            serie=comparaison.serie,
            prevues=comparaison.prevues,
            offre=comparaison.id_golden,
            entreprise=comparaison.entreprise,
            intitule=comparaison.intitule,
            choix=choix,
            nouvelle_en=comparaison.nouvelle_en,
            donnee_le=horloge.aujourd_hui(),
            ancienne=VersionComparee.model_validate(comparaison.ancienne),
            nouvelle=VersionComparee.model_validate(comparaison.nouvelle),
        )
    )
    comparaison.choisie_le = horloge.maintenant().astimezone(UTC)
    return comparaison


def series_en_cours(session: Session) -> set[str]:
    """Les séries qui ont encore une Comparaison à juger."""
    return set(session.scalars(select(Comparaison.serie).where(Comparaison.choisie_le.is_(None))))


def au_moins_la_moitie(favorables: int, defavorables: int, manquantes: int) -> bool | None:
    """La règle des 50 % ; `None` quand les `manquantes` pourraient la renverser."""
    prevues = favorables + defavorables + manquantes
    if 2 * favorables >= prevues:
        return True
    if 2 * (favorables + manquantes) < prevues:
        return False
    return None


@dataclass(frozen=True)
class RapportDeSerie:
    serie: str
    ancienne: VersionComparee
    nouvelle: VersionComparee
    gagnees: int
    """Les Comparaisons où l'utilisateur a préféré la nouvelle version."""
    nulles: int
    perdues: int
    prevues: int

    @property
    def total(self) -> int:
        return self.gagnees + self.nulles + self.perdues

    @property
    def manquantes(self) -> int:
        """Les Comparaisons prévues que l'utilisateur n'a pas pu juger, ou au choix illisible."""
        return max(self.prevues - self.total, 0)

    @property
    def remplace(self) -> bool | None:
        """La règle de #14 : la nouvelle version remplace l'ancienne si elle gagne ou fait jeu
        égal sur au moins 50 % des Comparaisons prévues. `None`, sans décision, quand les
        `manquantes` pourraient la renverser."""
        return au_moins_la_moitie(self.gagnees + self.nulles, self.perdues, self.manquantes)


def rapports(
    choix: Sequence[ChoixDeComparaison], en_cours: Collection[str]
) -> list[RapportDeSerie]:
    """Un rapport par série terminée, la plus récente en tête. Une série `en_cours` n'en a pas :
    il nommerait les versions avant le dernier choix."""
    series: dict[str, list[ChoixDeComparaison]] = {}
    for un_choix in choix:
        if un_choix.serie not in en_cours:
            series.setdefault(un_choix.serie, []).append(un_choix)
    recentes = sorted(
        series.items(), key=lambda s: (max(c.donnee_le for c in s[1]), s[0]), reverse=True
    )
    return [
        RapportDeSerie(
            serie=serie,
            ancienne=siennes[0].ancienne,
            nouvelle=siennes[0].nouvelle,
            gagnees=sum(c.choix == "nouvelle" for c in siennes),
            nulles=sum(c.choix == "egalite" for c in siennes),
            perdues=sum(c.choix == "ancienne" for c in siennes),
            prevues=max(c.prevues for c in siennes),
        )
        for serie, siennes in recentes
    ]
