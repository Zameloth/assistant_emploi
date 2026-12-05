"""Le golden set : les Offres que Théo labellise à l'aveugle (GLOSSARY.md).

Les Labels vivent dans `evaluation/golden_set/` du Dépôt emploi, écrits par le service Dépôt ;
Postgres ne garde que les Offres à labelliser (leur texte, déjà dans l'Offre canonique) et le
Label donné une seconde fois pour le mode cohérence. Rien ici ne lit une Adéquation : Théo ne
voit jamais ni score ni Verdict.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.fichiers import Label, OffreLabellisee, Piege
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.models import MotifNoGo, OffreGolden, ValeurLabel
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue

_LIEU = re.compile(r"^\**Lieu\**\s*:\s*(?P<lieu>[^,\n]+)", re.MULTILINE)


@dataclass(frozen=True)
class OffreALabelliser:
    offre_id: int
    id_golden: str
    """Son nom de fichier dans `evaluation/golden_set/` (sans `.md`)."""
    entreprise: str
    titre: str
    ville: str
    url: str | None
    texte: str | None


def identifiant_golden(dossier: str) -> str:
    """`Lumen-Analytics_2026-10-14` donne `lumen_analytics_2026_10_14`."""
    ascii_ = unicodedata.normalize("NFKD", dossier).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", ascii_.lower()).strip("_")


def importer_annonces(session: Session, depot: Depot, horloge: Horloge) -> int:
    """Importe l'`annonce.md` de chaque Candidature passée comme Offre à labelliser (intitulé,
    entreprise, URL et Source d'après son `suivi.yaml`, lieu d'après la ligne « Lieu » de
    l'annonce) ; renvoie le nombre d'Offres ajoutées. Idempotent. L'appelant valide la session."""
    annonces, suivis = depot.annonces(), depot.suivis()
    deja = set(session.scalars(select(OffreGolden.id_golden)))
    ajoutees = 0
    for dossier, texte in annonces.items():
        id_golden = identifiant_golden(dossier)
        if dossier not in suivis or id_golden in deja:
            continue
        offre = suivis[dossier].offre
        lieu = _LIEU.search(texte)
        resultat = enregistrer_offre(
            session,
            vue_le=horloge.maintenant(),
            source=offre.source,
            entreprise=offre.entreprise,
            titre=offre.intitule,
            ville=lieu["lieu"].strip() if lieu else "",
            url=str(offre.url) if offre.url else None,
            texte=texte,
        )
        ajouter_a_labelliser(session, resultat.offre.id, id_golden, horloge)
        ajoutees += 1
    session.flush()
    return ajoutees


def ajouter_a_labelliser(session: Session, offre_id: int, id_golden: str, horloge: Horloge) -> None:
    """Met une Offre canonique dans la pile de l'onglet Labels, sous le nom `id_golden` de son
    futur fichier. L'appelant valide la session."""
    session.add(
        OffreGolden(offre_id=offre_id, id_golden=id_golden, ajoutee_le=horloge.maintenant())
    )


def offres_du_golden_set(session: Session) -> list[OffreALabelliser]:
    """Toutes les Offres du golden set (labellisées ou non), dans l'ordre où elles ont été
    ajoutées."""
    lignes = session.execute(
        select(OffreGolden, OffreCanonique)
        .join(OffreCanonique, OffreCanonique.id == OffreGolden.offre_id)
        .order_by(OffreGolden.ajoutee_le, OffreGolden.offre_id)
    )
    return [
        OffreALabelliser(
            offre_id=offre.id,
            id_golden=golden.id_golden,
            entreprise=offre.entreprise,
            titre=offre.titre,
            ville=offre.ville,
            url=offre.premiere_url,
            texte=offre.texte_le_plus_long,
        )
        for golden, offre in lignes
    ]


def offres_a_labelliser(session: Session, depot: Depot) -> list[OffreALabelliser]:
    """La pile de l'onglet Labels : les Offres dont le fichier n'existe pas encore dans le golden
    set du Dépôt, dans l'ordre où elles ont été ajoutées."""
    labellisees = {offre.id for offre in depot.golden_set()}
    return [o for o in offres_du_golden_set(session) if o.id_golden not in labellisees]


def labelliser(
    session: Session,
    depot: Depot,
    offre_id: int,
    valeur: ValeurLabel,
    horloge: Horloge,
    *,
    motif: MotifNoGo | None = None,
    note: str | None = None,
) -> None:
    """Écrit le Label de l'Offre dans `evaluation/golden_set/` du Dépôt emploi (un commit du
    service Dépôt) ; le dernier geste l'emporte et les pièges déjà notés dans le fichier restent.
    Une note sans motif vaut motif « autre », qui exige une note. Lève `OffreInconnue` si l'Offre
    n'est pas à labelliser, `ValueError` pour un motif ou une note sur un go, ou un « autre » sans
    note, ou une erreur du Dépôt."""
    golden = session.get(OffreGolden, offre_id)
    offre = session.get(OffreCanonique, offre_id)
    if golden is None or offre is None:
        raise OffreInconnue(offre_id)
    note = (note or "").strip() or None
    if valeur == "go" and (motif or note):
        raise ValueError("seul un no-go porte un motif ou une note")
    label = Label(
        valeur="go" if valeur == "go" else "no-go",
        motif=motif or ("autre" if note else None),
        note=note,
        donne_le=horloge.aujourd_hui(),
    )
    precedent = next((o for o in depot.golden_set() if o.id == golden.id_golden), None)
    depot.ecrire_offre_labellisee(
        OffreLabellisee(
            id=golden.id_golden,
            intitule=offre.titre,
            entreprise=offre.entreprise,
            lieu=offre.ville,
            source=offre.apparitions[0].source,
            url=offre.premiere_url,
            label=label,
            pieges=precedent.pieges if precedent else [],
            texte=offre.texte_le_plus_long or "",
        )
    )


CIBLE_GO = 15
CIBLE_NO_GO = 15
CIBLE_ELIMINEES = 10
"""La stratification minimale du Protocole d'évaluation du matching."""


@dataclass(frozen=True)
class Stratification:
    go: int
    no_go: int
    """Les no-go qui ne tiennent pas à un Critère éliminatoire."""
    eliminees: int
    """Les no-go motivés par un Critère éliminatoire (vérité terrain du Pré-tri)."""
    avec_pieges: int
    """Les Offres qui portent au moins un piège volontaire."""
    pieges_manquants: list[Piege]
    """Les pièges du Protocole qu'aucune Offre ne porte encore."""
    cible_go: int = CIBLE_GO
    cible_no_go: int = CIBLE_NO_GO
    cible_eliminees: int = CIBLE_ELIMINEES

    @property
    def atteinte(self) -> bool:
        return (
            self.go >= self.cible_go
            and self.no_go >= self.cible_no_go
            and self.eliminees >= self.cible_eliminees
        )


def stratification(offres: list[OffreLabellisee]) -> Stratification:
    """Le rapport de stratification du golden set : go, no-go, éliminées et pièges."""
    presents = {piege for offre in offres for piege in offre.pieges}
    return Stratification(
        go=sum(o.label.valeur == "go" for o in offres),
        no_go=sum(o.label.valeur == "no-go" and not o.label.eliminee for o in offres),
        eliminees=sum(o.label.eliminee for o in offres),
        avec_pieges=sum(bool(o.pieges) for o in offres),
        pieges_manquants=[p for p in get_args(Piege) if p not in presents],
    )
