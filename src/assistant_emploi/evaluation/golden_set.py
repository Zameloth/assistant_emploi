"""Le golden set : les Offres que l'utilisateur labellise à l'aveugle (GLOSSARY.md).

Les Labels vivent dans `evaluation/golden_set/` du Dépôt emploi, écrits par le service Dépôt ;
Postgres ne garde que les Offres à labelliser (leur texte, déjà dans l'Offre canonique) et le
Label donné une seconde fois pour le mode cohérence. Rien ici ne lit une Adéquation : l'utilisateur
ne voit jamais ni score ni Verdict.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import get_args

from pydantic import HttpUrl, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.fichiers import (
    GoldenSet,
    Label,
    LabelGolden,
    OffreLabellisee,
    OffreSuivie,
    Piege,
)
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.annonces import (
    couper_les_appreciations,
    date_du_dossier,
    lieu_de,
    marqueur_restant,
)
from assistant_emploi.evaluation.models import (
    ORIGINES_A_L_AVEUGLE,
    MotifNoGo,
    OffreGolden,
    OrigineGolden,
    ValeurLabel,
)
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue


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
    texte_partiel: bool
    a_l_aveugle: bool
    """Offre d'alerte ou de tirage pas encore dévoilée : sans texte, elle se lit avant son Label."""


def identifiant_golden(dossier: str) -> str:
    """`Lumen-Analytics_2026-10-14` donne `lumen_analytics_2026_10_14`."""
    ascii_ = unicodedata.normalize("NFKD", dossier).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", ascii_.lower()).strip("_")


@dataclass
class RapportImport:
    ajoutees: list[str] = field(default_factory=list)
    """Les identifiants golden set des Offres ajoutées."""
    deja_connues: list[str] = field(default_factory=list)
    """Les dossiers sautés : une Offre existe déjà (évaluée, dans le golden set, ou vue)."""
    ignorees: dict[str, str] = field(default_factory=dict)
    """Les dossiers qu'il faut régler à la main, avec la raison : l'import échoue."""
    sans_lieu: list[str] = field(default_factory=list)
    """Les dossiers importés dont l'annonce n'a pas de ligne « Lieu »."""

    @property
    def reussi(self) -> bool:
        return not self.ignorees


def importer_annonces(session: Session, depot: Depot, horloge: Horloge) -> RapportImport:
    """Importe l'`annonce.md` de chaque Candidature passée comme Offre à labelliser : intitulé,
    entreprise, URL et Source d'après son `suivi.yaml` (qu'elle doit avoir), lieu d'après la ligne
    « Lieu » de l'annonce, jour de vue d'après la date du dossier. Les rubriques d'appréciation
    de l'annonce sont coupées ; une annonce qui garde un marqueur est refusée. Une annonce ne
    se rattache jamais à une Offre existante : elle est sautée. Idempotent. L'appelant valide
    la session."""
    annonces, suivis = depot.annonces(), depot.suivis()
    deja = set(session.scalars(select(OffreGolden.id_golden)))
    rapport = RapportImport()
    for dossier in sorted(annonces.keys() | suivis.keys()):
        id_golden = identifiant_golden(dossier)
        if id_golden in deja:
            rapport.deja_connues.append(dossier)
        elif dossier not in suivis:
            rapport.ignorees[dossier] = "annonce.md sans suivi.yaml"
        elif dossier not in annonces:
            rapport.ignorees[dossier] = "suivi.yaml sans annonce.md"
        elif (marqueur := _marqueur(annonces[dossier])) is not None:
            rapport.ignorees[dossier] = (
                f"appréciation restante ({marqueur!r}) : à nettoyer à la main"
            )
        elif _ajouter(
            session, suivis[dossier].offre, dossier, id_golden, annonces[dossier], horloge
        ):
            rapport.ajoutees.append(id_golden)
            if lieu_de(annonces[dossier]) is None:
                rapport.sans_lieu.append(dossier)
        else:
            rapport.deja_connues.append(dossier)
    return rapport


def _marqueur(annonce: str) -> str | None:
    return marqueur_restant(couper_les_appreciations(annonce))


def _ajouter(
    session: Session,
    offre: OffreSuivie,
    dossier: str,
    id_golden: str,
    annonce: str,
    horloge: Horloge,
) -> bool:
    """Crée l'Offre de l'annonce ; faux (rien n'est écrit) si une Offre existe déjà."""
    jour = date_du_dossier(dossier)
    vue_le = datetime.combine(jour, time(12), tzinfo=PARIS) if jour else horloge.maintenant()
    try:
        with session.begin_nested() as transaction:
            resultat = enregistrer_offre(
                session,
                vue_le=vue_le,
                source=offre.source,
                entreprise=offre.entreprise,
                titre=offre.intitule,
                ville=lieu_de(annonce) or "",
                url=str(offre.url) if offre.url else None,
                texte=couper_les_appreciations(annonce),
            )
            if not resultat.creee:
                transaction.rollback()
                return False
            ajouter_a_labelliser(session, resultat.offre.id, id_golden, horloge)
    except IntegrityError:
        return False
    return True


def ajouter_a_labelliser(
    session: Session,
    offre_id: int,
    id_golden: str,
    horloge: Horloge,
    *,
    origine: OrigineGolden = "candidature",
) -> None:
    """Met une Offre canonique dans la pile de l'onglet Labels, sous le nom `id_golden` de son
    futur fichier. L'appelant valide la session."""
    session.add(
        OffreGolden(
            offre_id=offre_id,
            id_golden=id_golden,
            ajoutee_le=horloge.maintenant(),
            origine=origine,
        )
    )


def ordre_a_l_aveugle(id_golden: str) -> str:
    """La clé de rang d'une Offre à l'aveugle (d'alerte ou de tirage) dans le Tri et dans la pile
    Labels : un hachage de son identifiant golden. Les identifiants d'Offre suivent l'ordre de la
    collecte (contigus par board) : les ranger par identifiant, ou par date d'ajout, laisserait
    deviner d'où vient une série d'Offres."""
    return hashlib.sha256(f"ordre:{id_golden}".encode()).hexdigest()


def offres_du_golden_set(session: Session) -> list[OffreALabelliser]:
    """Toutes les Offres du golden set (labellisées ou non, sans celles qui en sont sorties), dans
    l'ordre où elles ont été ajoutées."""
    lignes = session.execute(
        select(OffreGolden, OffreCanonique)
        .join(OffreCanonique, OffreCanonique.id == OffreGolden.offre_id)
        .where(OffreGolden.sortie_le.is_(None))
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
            texte=offre.texte_retenu,
            texte_partiel=offre.texte_retenu_partiel,
            a_l_aveugle=_est_a_l_aveugle(golden),
        )
        for golden, offre in lignes
    ]


def offres_a_labelliser(session: Session, golden: GoldenSet) -> list[OffreALabelliser]:
    """La pile de l'onglet Labels : les Offres dont le fichier n'existe pas encore dans le golden
    set du Dépôt (un fichier illisible compte : l'utilisateur le corrige à la main). Les
    Candidatures passées d'abord, dans l'ordre où elles ont été ajoutées, puis les Offres à
    l'aveugle (d'alerte ou de tirage) dans l'ordre de `ordre_a_l_aveugle`."""
    existants = fichiers_existants(golden)
    tirees = set(
        session.scalars(
            select(OffreGolden.id_golden).where(OffreGolden.origine.in_(ORIGINES_A_L_AVEUGLE))
        )
    )
    pile = [o for o in offres_du_golden_set(session) if o.id_golden not in existants]
    return sorted(pile, key=lambda o: (o.id_golden in tirees, _rang_labels(o, tirees)))


def _rang_labels(offre: OffreALabelliser, tirees: set[str]) -> str:
    return ordre_a_l_aveugle(offre.id_golden) if offre.id_golden in tirees else ""


def _est_a_l_aveugle(golden: OffreGolden) -> bool:
    return golden.origine in ORIGINES_A_L_AVEUGLE and golden.devoilee_le is None


def devoiler(session: Session, offre_id: int, horloge: Horloge) -> None:
    """Note que le Label du golden set de l'Offre existe : une Offre d'alerte à l'aveugle montre
    alors son Adéquation. Sans effet si elle est déjà notée. L'appelant valide la session."""
    golden = session.get(OffreGolden, offre_id)
    if golden is not None and golden.devoilee_le is None:
        golden.devoilee_le = horloge.maintenant()


class LabelDejaDonne(Exception):
    """Le fichier du golden set (ou le Label de cohérence) de l'Offre existe déjà : un Label ne se
    réécrit pas, ce qui préserverait mal les corrections faites à la main."""


class OffreSansTexte(Exception):
    """L'Offre à l'aveugle n'a aucun texte : elle se lit, ou sort du golden set, avant tout
    Label."""


class SortieRefusee(Exception):
    """L'Offre à l'aveugle ne peut pas sortir du golden set : son texte est complet, ou elle en est
    déjà sortie. Le message dit laquelle de ces raisons."""


def sortir_du_golden_set(
    session: Session, depot: Depot, offre_id: int, horloge: Horloge
) -> OrigineGolden:
    """« Texte indisponible » (#150) : l'Offre à l'aveugle sans aucun texte, ou qui n'a qu'un
    extrait, sort du golden set, sans Label ni écriture au Dépôt emploi, et montre son Adéquation.
    Renvoie son origine. Lève `OffreInconnue` si elle n'est pas une Offre d'alerte ou de tirage du
    golden set, `LabelDejaDonne` si elle a son Label (les fichiers du Dépôt font foi, ADR 0001),
    `SortieRefusee` si son texte est complet ou si elle en est déjà sortie, ou une erreur du
    Dépôt. L'appelant valide la session."""
    golden = session.get(OffreGolden, offre_id)
    offre = session.get(OffreCanonique, offre_id)
    if golden is None or offre is None or golden.origine not in ORIGINES_A_L_AVEUGLE:
        raise OffreInconnue(offre_id)
    if golden.sortie_le is not None:
        raise SortieRefusee("Cette Offre est déjà sortie du golden set")
    if golden.devoilee_le is not None or golden.id_golden in fichiers_existants(depot.golden_set()):
        raise LabelDejaDonne(golden.id_golden)
    texte = offre.texte_de_l_offre
    if texte is not None and not texte.partiel:
        raise SortieRefusee("Cette Offre a son texte complet : go ou no-go")
    golden.sortie_le = golden.devoilee_le = horloge.maintenant()
    return golden.origine


def fichiers_existants(golden: GoldenSet) -> set[str]:
    """Les identifiants golden qui ont leur fichier de Label au Dépôt ; un fichier illisible
    compte : l'utilisateur le corrige à la main."""
    return {o.id for o in golden.offres} | set(golden.illisibles)


def valeur_du_fichier(valeur: ValeurLabel) -> LabelGolden:
    """`no_go` (API, base) s'écrit `no-go` dans les fichiers du Dépôt emploi."""
    return "go" if valeur == "go" else "no-go"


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
    service Dépôt). Une note sans motif vaut motif « autre », qui exige une note. Lève
    `OffreInconnue` si l'Offre n'est pas à labelliser (ou plus : sortie du golden set),
    `LabelDejaDonne` si son fichier existe déjà, `OffreSansTexte` si elle est à l'aveugle et n'a
    aucun texte, `ValueError` pour un motif ou une note sur un go, un « autre » sans note ou une URL
    refusée, ou une erreur du Dépôt."""
    golden = session.get(OffreGolden, offre_id)
    offre = session.get(OffreCanonique, offre_id)
    if golden is None or offre is None or golden.sortie_le is not None:
        raise OffreInconnue(offre_id)
    if golden.id_golden in fichiers_existants(depot.golden_set()):
        raise LabelDejaDonne(golden.id_golden)
    texte = offre.texte_de_l_offre
    if texte is None and _est_a_l_aveugle(golden):
        raise OffreSansTexte(offre_id)
    note = (note or "").strip() or None
    if valeur == "go" and (motif or note):
        raise ValueError("seul un no-go porte un motif ou une note")
    url = offre.premiere_url
    if url is not None:
        try:
            TypeAdapter(HttpUrl).validate_python(url)
        except ValidationError as erreur:
            raise ValueError(f"URL de l'Offre refusée : {url!r}") from erreur
    label = Label(
        valeur=valeur_du_fichier(valeur),
        motif=motif or ("autre" if note else None),
        note=note,
        donne_le=horloge.aujourd_hui(),
    )
    depot.ecrire_offre_labellisee(
        OffreLabellisee(
            id=golden.id_golden,
            intitule=offre.titre,
            entreprise=offre.entreprise,
            lieu=offre.ville,
            source=offre.apparitions[0].source,
            url=url,
            label=label,
            texte=texte.contenu if texte else "",
            texte_partiel=texte.partiel if texte else False,
        )
    )
    devoiler(session, offre_id, horloge)


CIBLE_GO = 15
CIBLE_NO_GO = 15
CIBLE_ELIMINEES = 10
"""La stratification minimale du Protocole d'évaluation du matching."""


@dataclass(frozen=True)
class Stratification:
    go: int
    no_go: int
    """Les no-go qui ne tiennent pas à un Critère éliminatoire : des Offres qui pourraient passer
    mais que l'utilisateur ne veut pas. Cible disjointe de celle des éliminées."""
    eliminees: int
    """Les no-go motivés par un Critère éliminatoire (vérité terrain du Pré-tri)."""
    no_go_total: int
    """Tous les no-go, éliminées comprises : une information, sans cible."""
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
        no_go_total=sum(o.label.valeur == "no-go" for o in offres),
        avec_pieges=sum(bool(o.pieges) for o in offres),
        pieges_manquants=[p for p in get_args(Piege) if p not in presents],
    )
