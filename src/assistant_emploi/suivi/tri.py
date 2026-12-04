"""Le Tri : la pile des Offres évaluées à trier, les gestes de Théo et les Labels du live set.

Le Digest (#51) n'existe pas encore : la pile est faite des Offres dont l'Adéquation est
terminée et sur lesquelles Théo n'a rien décidé. `selection_du_tri` est la couture que le
Digest restreindra à ses Offres.
"""

from dataclasses import dataclass
from datetime import UTC, timedelta

from sqlalchemy import Engine, Exists, Select, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, adequation_lue
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.models import Label, ValeurLabel
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.suivi.models import CandidatureEnCache, DecisionTri, OffreTriee


@dataclass(frozen=True)
class OffreATrier:
    """Une Offre telle que la montrent la pile et sa fiche, avec sa dernière Adéquation."""

    id: int
    entreprise: str
    titre: str
    ville: str
    url: str | None
    texte: str | None
    """Le plus long texte connu de l'annonce."""
    adequation: AdequationLue


@dataclass(frozen=True)
class Tri:
    pile: list[OffreATrier]
    """Les Alertes immédiates en tête, puis par score décroissant."""
    plus_tard: list[OffreATrier]
    """« Je vois plus tard », à reprendre une fois la pile vide."""
    passer: int
    """Les Offres au Verdict « passer » : seulement comptées."""
    eliminees: int
    """Les Offres écartées par un Critère éliminatoire : seulement comptées."""


def selection_du_tri() -> Select[tuple[OffreCanonique, Adequation]]:
    """Les Offres candidates au Tri, chacune avec sa dernière Adéquation terminée.

    La couture du Digest (#51) : il restreindra cette sélection aux Offres qu'il a présentées.
    """
    derniere = (
        select(func.max(Adequation.id))
        .where(Adequation.offre_id == OffreCanonique.id)
        .correlate(OffreCanonique)
        .scalar_subquery()
    )
    return (
        select(OffreCanonique, Adequation)
        .join(Adequation, Adequation.id == derniere)
        .where(Adequation.etape == "terminee")
        .order_by(OffreCanonique.id)
    )


def _en_attente() -> Select[tuple[OffreCanonique, Adequation, DecisionTri | None]]:
    """Les Offres du Tri sur lesquelles rien n'est décidé (« plus tard » compris), sans
    Candidature, avec leur éventuelle décision « plus tard »."""
    return (
        selection_du_tri()
        .add_columns(OffreTriee.decision)
        .outerjoin(OffreTriee, OffreTriee.offre_id == OffreCanonique.id)
        .where((OffreTriee.decision.is_(None)) | (OffreTriee.decision == "plus_tard"))
        .where(~_a_une_candidature())
    )


def lire_tri(session: Session) -> Tri:
    lignes = session.execute(_en_attente()).all()
    offres = [_a_trier(offre, adequation) for offre, adequation, decision in lignes if not decision]
    plus_tard = [_a_trier(offre, adequation) for offre, adequation, decision in lignes if decision]
    pile = [o for o in offres if _a_presenter(o.adequation)]
    ordre = lambda o: (not o.adequation.alerte_immediate, -_score(o.adequation))  # noqa: E731
    return Tri(
        pile=sorted(pile, key=ordre),
        plus_tard=sorted(plus_tard, key=ordre),
        passer=sum(1 for o in offres if _verdict(o.adequation) == "passer"),
        eliminees=sum(1 for o in offres if o.adequation.eliminee),
    )


@dataclass(frozen=True)
class LabelDonne:
    valeur: ValeurLabel
    motif: str | None


@dataclass(frozen=True)
class FicheOffre:
    offre: OffreATrier
    decision: DecisionTri | None
    label: LabelDonne | None


def _a_une_candidature() -> Exists:
    """Une Offre qui a sa Candidature (créée à la main, par exemple) n'est plus à trier."""
    return (
        select(CandidatureEnCache.dossier)
        .where(CandidatureEnCache.offre_id == OffreCanonique.id)
        .exists()
    )


def lire_fiche(session: Session, offre_id: int) -> FicheOffre | None:
    """L'Offre, sa dernière Adéquation terminée, sa décision et son Label ; `None` si l'Offre
    est inconnue ou pas encore évaluée."""
    ligne = session.execute(selection_du_tri().where(OffreCanonique.id == offre_id)).one_or_none()
    if ligne is None:
        return None
    triee = session.get(OffreTriee, offre_id)
    label = session.scalar(select(Label).where(Label.offre_id == offre_id))
    return FicheOffre(
        offre=_a_trier(*ligne),
        decision=triee.decision if triee else None,
        label=LabelDonne(label.valeur, label.motif) if label else None,
    )


def _verdict(adequation: AdequationLue) -> str | None:
    return adequation.complete.verdict if adequation.complete else None


def _score(adequation: AdequationLue) -> float:
    return adequation.complete.score if adequation.complete else 0.0


def _a_presenter(adequation: AdequationLue) -> bool:
    """Ni éliminée, ni au Verdict « passer »."""
    return adequation.complete is not None and adequation.complete.verdict != "passer"


def _a_trier(offre: OffreCanonique, adequation: Adequation) -> OffreATrier:
    textes = [a.texte for a in offre.apparitions if a.texte]
    return OffreATrier(
        id=offre.id,
        entreprise=offre.entreprise,
        titre=offre.titre,
        ville=offre.ville,
        url=next((a.url for a in offre.apparitions if a.url), None),
        texte=max(textes, key=len) if textes else None,
        adequation=adequation_lue(adequation),
    )


def ecarter(session: Session, offre_id: int, motif: str | None, horloge: Horloge) -> None:
    """« Pas intéressé » : l'Offre est écartée, avec un Label no-go et son motif facultatif.
    Lève `OffreInconnue`. L'appelant valide la session."""
    _decider(session, offre_id, "ecartee", horloge)
    _labelliser(session, offre_id, "no_go", motif, horloge)


def _decider(session: Session, offre_id: int, decision: DecisionTri, horloge: Horloge) -> None:
    if session.get(OffreCanonique, offre_id) is None:
        raise OffreInconnue(offre_id)
    triee = session.get(OffreTriee, offre_id) or OffreTriee(offre_id=offre_id)
    triee.decision = decision
    triee.decidee_le = horloge.maintenant().astimezone(UTC)
    session.add(triee)


def _labelliser(
    session: Session, offre_id: int, valeur: ValeurLabel, motif: str | None, horloge: Horloge
) -> None:
    """Le dernier geste l'emporte : un Label par Offre."""
    label = session.scalar(select(Label).where(Label.offre_id == offre_id)) or Label(
        offre_id=offre_id
    )
    label.valeur = valeur
    label.motif = motif or None
    label.adequation_id = session.scalar(
        select(func.max(Adequation.id)).where(Adequation.offre_id == offre_id)
    )
    label.donne_le = horloge.maintenant().astimezone(UTC)
    session.add(label)


def plus_tard(session: Session, offre_id: int, horloge: Horloge) -> None:
    """« Je vois plus tard » : aucun Label, l'Offre attend la fin de la pile. Lève
    `OffreInconnue`. L'appelant valide la session."""
    _decider(session, offre_id, "plus_tard", horloge)


def noter_je_postule(session: Session, offre_id: int, horloge: Horloge) -> None:
    """« Je postule » : Label go. La Candidature elle-même est créée par
    `suivi.candidatures.creer_candidature`. L'appelant valide la session."""
    _decider(session, offre_id, "postulee", horloge)
    _labelliser(session, offre_id, "go", None, horloge)


def actualiser_offres_ignorees(depot: Depot, engine: Engine, horloge: Horloge) -> int:
    """La tâche planifiée : passe en « ignorée » les Offres restées sans décision au-delà du
    délai `ignoree_jours` d'`attentes.yaml` ; renvoie leur nombre."""
    delai = depot.attentes().delais.ignoree_jours
    with Session(engine) as session, session.begin():
        return marquer_ignorees(session, horloge, delai)


def marquer_ignorees(session: Session, horloge: Horloge, delai_jours: int) -> int:
    """Passe en « ignorée » chaque Offre sans décision (ou « plus tard ») entrée dans la pile
    depuis au moins `delai_jours` jours. Faute de Digest (#51), l'entrée dans la pile est la
    date de son Adéquation. L'appelant valide la session."""
    aujourd_hui = horloge.aujourd_hui()
    ignorees = [
        offre.id
        for offre, adequation, _ in session.execute(_en_attente())
        if en_utc(adequation.evaluee_le).astimezone(PARIS).date() + timedelta(days=delai_jours)
        <= aujourd_hui
    ]
    for offre_id in ignorees:
        _decider(session, offre_id, "ignoree", horloge)
    return len(ignorees)
