"""Le Tri : la pile des Offres évaluées à trier, les gestes de l'utilisateur et la tâche « ignorée
».

La pile est faite des Offres dont une Adéquation est terminée et sur lesquelles l'utilisateur n'a
rien décidé ; le Digest n'en annonce que les nouvelles, sans la restreindre. Le délai « ignorée »
court depuis la première présentation de l'Offre (Digest ou Alerte immédiate), ou, si elle n'a
jamais été présentée, depuis sa première Adéquation terminée.

Les Labels du live set sont écrits par `evaluation.live_set`.

Une Offre d'alerte tirée au sort (`evaluation.alerte_aveugle`) est à l'aveugle tant que
l'utilisateur n'a pas donné son Label du golden set : elle est toujours dans la pile, en tête et
dans l'ordre d'un hachage de son identifiant golden, quel que soit son Verdict, et n'entre dans
aucun décompte. Ni son score, ni son Verdict, ni son rang ne doivent la trahir ; l'API et les
notifications masquent le reste.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import ColumnElement, Engine, Exists, Select, and_, case, exists, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import (
    AdequationLue,
    derniere_adequation,
    dernieres_adequations_terminees,
    offres_evaluees,
)
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.alerte_aveugle import (
    ORIGINES_A_L_AVEUGLE,
    est_a_l_aveugle,
    rang_a_l_aveugle,
)
from assistant_emploi.evaluation.live_set import LabelLu, lire_label, noter_label
from assistant_emploi.evaluation.models import MotifNoGo, OffreGolden, ValeurLabel
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.notifications.models import PresentationOffre
from assistant_emploi.suivi.cache import CandidatureResumee
from assistant_emploi.suivi.candidatures import OffreInconnue, creer_candidature
from assistant_emploi.suivi.models import CandidatureEnCache, DecisionTri, OffreTriee

EtatAdequation = Literal["absente", "en_cours", "terminee"]
"""`en_cours` : Pré-tri fait, Adéquation complète à faire (en file, ou interrompue)."""


class OffreAAveugle(Exception):
    """L'Offre est une Offre d'alerte dont l'utilisateur n'a pas encore donné le Label : son premier
    geste est go ou no-go, jamais un geste du Tri."""


@dataclass(frozen=True)
class OffreResumee:
    id: int
    entreprise: str
    titre: str
    ville: str
    url: str | None
    texte: str | None
    """Le texte retenu de l'Offre (`OffreCanonique.texte_retenu`) : un texte complet, à défaut
    un extrait d'alerte."""
    texte_partiel: bool
    """Le texte retenu n'est qu'un extrait : l'utilisateur peut encore lire la page."""
    publiee_le: date | None
    """`OffreCanonique.publiee_le` : vide si aucune Source ne la date."""
    publiee_le_approximative: bool
    """Seule Indeed la donne, déduite d'une ancienneté."""
    disparue: bool
    """`OffreCanonique.disparue_le` : sa Source ne la liste plus, sa page n'est plus à ouvrir."""


@dataclass(frozen=True)
class OffreATrier:
    offre: OffreResumee
    adequation: AdequationLue
    """Sa dernière Adéquation terminée."""
    a_l_aveugle: bool = False
    ordre_a_l_aveugle: str = ""
    """Sa clé de rang tant qu'elle est à l'aveugle (`evaluation.golden_set.ordre_a_l_aveugle`)."""
    """Offre d'alerte tirée dont l'utilisateur n'a pas encore donné le Label : son Adéquation ne se
    montre pas."""
    passee_au_golden_set: bool = False
    """À l'aveugle, déjà labellisée, ou sortie du golden set faute de texte."""


@dataclass(frozen=True)
class Tri:
    pile: list[OffreATrier]
    """Les Alertes immédiates en tête, puis par score décroissant."""
    a_lire: list[OffreATrier]
    """La file « À lire » (#149) : les Offres de la pile qui valent une lecture (`_est_a_lire`), par
    score décroissant. Une vue : elles restent dans la pile, à leur rang."""
    plus_tard: list[OffreATrier]
    """« Je vois plus tard », à reprendre une fois la pile vide."""
    nb_passer: int
    """Les Offres au Verdict « passer » : seulement comptées."""
    nb_eliminees: int
    """Les Offres écartées par un Critère éliminatoire : seulement comptées."""


@dataclass(frozen=True)
class FicheOffre:
    offre: OffreResumee
    etat_adequation: EtatAdequation
    adequation: AdequationLue | None
    """Sa dernière Adéquation terminée, s'il y en a une."""
    decision: DecisionTri | None
    label: LabelLu | None
    dossier: str | None
    """Le dossier de sa Candidature, si elle en a une."""
    a_l_aveugle: bool = False


def selection_du_tri() -> Select[tuple[OffreCanonique, datetime]]:
    """Les Offres candidates au Tri, avec la date où elles y sont entrées : celle de leur
    première présentation, ou à défaut de leur première Adéquation terminée. Pour une Offre à
    l'aveugle (d'alerte ou de tirage) dévoilée, par son Label ou par sa sortie du golden set, celle
    de son dévoilement : c'est alors que l'utilisateur la voit, quelle que soit l'ancienneté de son
    Adéquation."""
    evaluees = offres_evaluees().subquery()
    entree = case(
        (
            and_(
                OffreGolden.origine.in_(ORIGINES_A_L_AVEUGLE), OffreGolden.devoilee_le.is_not(None)
            ),
            OffreGolden.devoilee_le,
        ),
        else_=func.coalesce(PresentationOffre.presentee_le, evaluees.c.premiere_le),
    )
    return (
        select(OffreCanonique, entree)
        .join(evaluees, evaluees.c.offre_id == OffreCanonique.id)
        .outerjoin(PresentationOffre, PresentationOffre.offre_id == OffreCanonique.id)
        .outerjoin(OffreGolden, OffreGolden.offre_id == OffreCanonique.id)
        .order_by(OffreCanonique.id)
    )


def reevaluable() -> ColumnElement[bool]:
    """L'Offre canonique peut recevoir une nouvelle Adéquation quand son texte complet arrive
    (#112, #128). Ni une Offre du golden set, qui garde l'Adéquation que l'utilisateur labellise
    (sauf si elle en est sortie, #150), ni une Offre décidée dans le Tri (« plus tard » mis à part)
    ou qui a sa Candidature : la réévaluer ne la remettrait pas dans la pile."""
    return and_(
        ~exists().where(OffreGolden.offre_id == OffreCanonique.id, OffreGolden.sortie_le.is_(None)),
        ~exists().where(
            OffreTriee.offre_id == OffreCanonique.id, OffreTriee.decision != "plus_tard"
        ),
        ~exists().where(CandidatureEnCache.offre_id == OffreCanonique.id),
    )


def _a_une_candidature() -> Exists:
    """Une Offre qui a sa Candidature (créée à la main, par exemple) n'est plus à trier."""
    return (
        select(CandidatureEnCache.dossier)
        .where(CandidatureEnCache.offre_id == OffreCanonique.id)
        .exists()
    )


@dataclass(frozen=True)
class _EnAttente:
    offre: OffreATrier
    entree_le: datetime
    plus_tard: bool


def _en_attente(session: Session) -> list[_EnAttente]:
    """Les Offres du Tri sur lesquelles rien n'est décidé (« plus tard » compris), sans
    Candidature."""
    lignes = session.execute(
        selection_du_tri()
        .add_columns(OffreTriee.decision, OffreGolden.offre_id.is_not(None))
        .outerjoin(OffreTriee, OffreTriee.offre_id == OffreCanonique.id)
        .where((OffreTriee.decision.is_(None)) | (OffreTriee.decision == "plus_tard"))
        .where(~_a_une_candidature())
    ).all()
    adequations = dernieres_adequations_terminees(session, [offre.id for offre, *_ in lignes])
    aveugles = rang_a_l_aveugle(session, [offre.id for offre, *_ in lignes])
    return [
        _EnAttente(
            OffreATrier(
                _resumee(offre),
                adequations[offre.id],
                offre.id in aveugles,
                aveugles.get(offre.id, ""),
                passee_au_golden_set,
            ),
            en_utc(entree_le),
            decision == "plus_tard",
        )
        for offre, entree_le, decision, passee_au_golden_set in lignes
    ]


def _ordre(offre: OffreATrier) -> tuple[bool, bool, float, int | str]:
    """Les Offres à l'aveugle en tête, dans l'ordre de leur clé de rang (un hachage : ni leur score,
    ni l'ordre de la collecte) ; puis les Alertes immédiates, puis le score décroissant."""
    if offre.a_l_aveugle:
        return (False, False, 0.0, offre.ordre_a_l_aveugle)
    return (True, not offre.adequation.alerte_immediate, -(offre.adequation.score or 0.0), 0)


def _est_a_lire(offre: OffreATrier) -> bool:
    """Une Offre de la pile jugée « postuler sous condition » sur son seul résumé, dont la page
    peut encore s'ouvrir. Jamais une Offre du golden set : à l'aveugle, sa présence dans la file
    trahirait son Verdict ; labellisée, la lire ne referait pas son Adéquation ; sortie, son texte
    n'existe plus."""
    return (
        not offre.a_l_aveugle
        and not offre.passee_au_golden_set
        and offre.adequation.verdict == "postuler_sous_condition"
        and offre.offre.texte is None
        and offre.offre.url is not None
        and not offre.offre.disparue
    )


def lire_tri(session: Session) -> Tri:
    en_attente = _en_attente(session)
    sans_decision = [e.offre for e in en_attente if not e.plus_tard]
    comptables = [o for o in sans_decision if not o.a_l_aveugle]
    pile = sorted(
        (o for o in sans_decision if o.a_l_aveugle or o.adequation.verdict not in (None, "passer")),
        key=_ordre,
    )
    return Tri(
        pile=pile,
        a_lire=sorted(filter(_est_a_lire, pile), key=lambda o: -(o.adequation.score or 0.0)),
        plus_tard=sorted((e.offre for e in en_attente if e.plus_tard), key=_ordre),
        nb_passer=sum(1 for o in comptables if o.adequation.verdict == "passer"),
        nb_eliminees=sum(1 for o in comptables if o.adequation.eliminee),
    )


def lire_fiche(session: Session, offre_id: int) -> FicheOffre | None:
    """Toute Offre connue, quel que soit l'état de son Adéquation ; `None` si l'Offre est
    inconnue."""
    offre = session.get(OffreCanonique, offre_id)
    if offre is None:
        return None
    adequation = dernieres_adequations_terminees(session, [offre_id]).get(offre_id)
    if adequation is not None:
        etat: EtatAdequation = "terminee"
    else:
        etat = "en_cours" if derniere_adequation(session, offre_id) else "absente"
    triee = session.get(OffreTriee, offre_id)
    return FicheOffre(
        offre=_resumee(offre),
        etat_adequation=etat,
        adequation=adequation,
        decision=triee.decision if triee else None,
        label=lire_label(session, offre_id),
        dossier=session.scalar(
            select(CandidatureEnCache.dossier).where(CandidatureEnCache.offre_id == offre_id)
        ),
        a_l_aveugle=est_a_l_aveugle(session, offre_id),
    )


def _resumee(offre: OffreCanonique) -> OffreResumee:
    return OffreResumee(
        id=offre.id,
        entreprise=offre.entreprise,
        titre=offre.titre,
        ville=offre.ville,
        url=offre.lien_de_candidature.url,
        texte=offre.texte_retenu,
        texte_partiel=offre.texte_retenu_partiel,
        publiee_le=offre.publiee_le,
        publiee_le_approximative=offre.publiee_le_approximative,
        disparue=offre.disparue_le is not None,
    )


def ecarter(
    session: Session,
    offre_id: int,
    horloge: Horloge,
    *,
    motif: MotifNoGo | None = None,
    note: str | None = None,
) -> None:
    """« Pas intéressé » : l'Offre est écartée, avec un Label no-go et son motif facultatif
    (un Critère éliminatoire, ou une note libre). Lève `OffreInconnue`, ou `OffreAAveugle` tant
    que l'Offre attend son Label du golden set. L'appelant valide la session."""
    _refuser_a_l_aveugle(session, offre_id)
    _decider(session, offre_id, "ecartee", horloge)
    _labelliser(session, offre_id, "no_go", horloge, motif=motif, note=note)


def plus_tard(session: Session, offre_id: int, horloge: Horloge) -> None:
    """« Je vois plus tard » : aucun Label, l'Offre attend la fin de la pile. Lève
    `OffreInconnue` ou `OffreAAveugle`. L'appelant valide la session."""
    _refuser_a_l_aveugle(session, offre_id)
    _decider(session, offre_id, "plus_tard", horloge)


def postuler(
    session: Session, depot: Depot, offre_id: int, horloge: Horloge, *, depuis_le_tri: bool
) -> CandidatureResumee:
    """Crée la Candidature « en préparation » de l'Offre ; depuis le Tri (« Je postule »), note
    aussi la décision et le Label go du live set. Le seul chemin de création d'une Candidature.

    Ordre des écritures : le Dépôt emploi d'abord (le service Dépôt commite et pousse le
    `suivi.yaml`), puis la base dans la session de l'appelant (cache des Candidatures, décision,
    Label), qu'il valide. Si cette seconde écriture échoue, la Candidature existe quand même
    dans le Dépôt, qui l'emporte : la reconstruction du cache la réinscrit et la rattache à son
    Offre par l'URL, ce qui la retire de la pile ; seul le Label go est perdu.
    Lève `OffreInconnue`, `OffreAAveugle` (depuis le Tri), `CandidatureExistante` ou une erreur
    du Dépôt.
    """
    if depuis_le_tri:
        _refuser_a_l_aveugle(session, offre_id)
    candidature = creer_candidature(session, depot, offre_id, horloge.aujourd_hui())
    if depuis_le_tri:
        _decider(session, offre_id, "postulee", horloge)
        _labelliser(session, offre_id, "go", horloge)
    return candidature


def _refuser_a_l_aveugle(session: Session, offre_id: int) -> None:
    if est_a_l_aveugle(session, offre_id):
        raise OffreAAveugle(offre_id)


def _decider(session: Session, offre_id: int, decision: DecisionTri, horloge: Horloge) -> None:
    if session.get(OffreCanonique, offre_id) is None:
        raise OffreInconnue(offre_id)
    triee = session.get(OffreTriee, offre_id) or OffreTriee(offre_id=offre_id)
    triee.decision = decision
    triee.decidee_le = horloge.maintenant().astimezone(UTC)
    session.add(triee)


def _labelliser(
    session: Session,
    offre_id: int,
    valeur: ValeurLabel,
    horloge: Horloge,
    *,
    motif: MotifNoGo | None = None,
    note: str | None = None,
) -> None:
    adequation = dernieres_adequations_terminees(session, [offre_id]).get(offre_id)
    noter_label(
        session,
        offre_id,
        valeur,
        adequation_id=adequation.id if adequation else None,
        donne_le=horloge.maintenant(),
        motif=motif,
        note=note,
    )


def actualiser_offres_ignorees(depot: Depot, engine: Engine, horloge: Horloge) -> int:
    """La tâche planifiée : passe en « ignorée » les Offres restées sans décision au-delà du
    délai `ignoree_jours` d'`attentes.yaml` ; renvoie leur nombre."""
    delai = depot.attentes().delais.ignoree_jours
    with Session(engine) as session, session.begin():
        return _marquer_ignorees(session, horloge, delai)


def _marquer_ignorees(session: Session, horloge: Horloge, delai_jours: int) -> int:
    """Passe en « ignorée » chaque Offre sans décision (ou « plus tard ») entrée dans le Tri
    depuis au moins `delai_jours` jours. Une Offre éliminée n'est jamais « ignorée » : c'est un
    état à part (#7)."""
    aujourd_hui = horloge.aujourd_hui()
    ignorees = [
        e.offre.offre.id
        for e in _en_attente(session)
        if not e.offre.a_l_aveugle  # elle attend son Label ; l'« ignorer » trahirait son Pré-tri
        and not e.offre.adequation.eliminee
        and e.entree_le.astimezone(PARIS).date() + timedelta(days=delai_jours) <= aujourd_hui
    ]
    for offre_id in ignorees:
        _decider(session, offre_id, "ignoree", horloge)
    return len(ignorees)
