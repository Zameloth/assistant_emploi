"""Les propositions de l'assistant : calcul des délais, file « À confirmer », confirmation.

Une proposition ne change rien tant que Théo ne la confirme pas ; la confirmer passe par le
service Dépôt, seul écrivain du Dépôt emploi (ADR 0001).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import cast

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import Evenement, SuiviCandidature, TypeEntretien
from assistant_emploi.depot.port import Depot, Transition
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.jours_ouvres import ajouter_jours_ouvres
from assistant_emploi.suivi.etats import EtatCandidature
from assistant_emploi.suivi.models import CandidatureEnCache, PropositionEnBase


class PropositionInconnue(LookupError):
    """Aucune proposition de cet identifiant."""


class PropositionDejaTraitee(ValueError):
    """La proposition a déjà été confirmée ou écartée."""


class SaisieIncomplete(ValueError):
    """La confirmation d'un Entretien exige sa date et son type."""


@dataclass(frozen=True)
class PropositionResumee:
    id: int
    dossier: str
    type: str
    statut: str
    creee_le: datetime
    date_entretien: datetime | None
    type_entretien: str | None


def actualiser_propositions(engine: Engine, depot: Depot, horloge: Horloge) -> int:
    """Calcule et enregistre les propositions dues, en une transaction ; renvoie leur nombre."""
    with Session(engine) as session, session.begin():
        return len(calculer_propositions(session, depot, horloge))


def calculer_propositions(
    session: Session, depot: Depot, horloge: Horloge
) -> list[PropositionResumee]:
    """Crée les propositions que les délais d'`attentes.yaml` rendent dues ; renvoie les
    nouvelles. L'appelant valide la session."""
    delais = depot.attentes().delais
    aujourd_hui = horloge.aujourd_hui()
    creees = []
    for dossier, suivi in depot.suivis().items():
        if suivi.etat not in ("envoyee", "en_entretien") or suivi.envoi is None:
            continue
        echeance = ajouter_jours_ouvres(suivi.envoi.date, delais.relance_jours_ouvres)
        if (
            echeance <= aujourd_hui
            and _relance_possible(suivi, horloge)
            and not _deja_proposee(session, dossier, "relance")
        ):
            creees.append(_creer(session, dossier, "relance", horloge))
        if (
            suivi.etat == "envoyee"
            and suivi.envoi.date + timedelta(days=delais.sans_reponse_jours) <= aujourd_hui
            and not any(e.type == "reponse" for e in suivi.evenements)
            and not _deja_proposee(session, dossier, "sans_reponse")
        ):
            creees.append(_creer(session, dossier, "sans_reponse", horloge))
    return [_resume(ligne) for ligne in creees]


def proposer_abandons(
    session: Session, offre_ids: Iterable[int], horloge: Horloge
) -> list[PropositionResumee]:
    """Propose l'abandon des Candidatures encore avant l'Envoi dont l'Offre a disparu de sa
    Source. Le point d'entrée de la détection de disparition, qui n'existe pas encore : la
    collecte (#41) ne note que `derniere_vue_le`. L'appelant valide la session."""
    dossiers = session.scalars(
        select(CandidatureEnCache.dossier)
        .where(
            CandidatureEnCache.offre_id.in_(list(offre_ids)),
            CandidatureEnCache.etat.in_(("en_preparation", "prete")),
        )
        .order_by(CandidatureEnCache.dossier)
    )
    creees = [
        _creer(session, dossier, "abandon", horloge)
        for dossier in dossiers
        if not _deja_proposee(session, dossier, "abandon")
    ]
    return [_resume(ligne) for ligne in creees]


def _relance_possible(suivi: SuiviCandidature, horloge: Horloge) -> bool:
    """Un contact à relancer, aucune réponse de l'employeur, aucune Relance déjà faite, et
    aucun Entretien encore à venir (il suspend la Relance)."""
    types = {e.type for e in suivi.evenements}
    return (
        bool(suivi.contacts)
        and not types & {"reponse", "relance"}
        and not any(
            _instant(e.date) > horloge.maintenant()
            for e in suivi.evenements
            if e.type == "entretien"
        )
    )


def _instant(moment: date | datetime) -> datetime:
    """Un jour seul vaut minuit ; un instant sans fuseau est à l'heure de Paris."""
    if not isinstance(moment, datetime):
        moment = datetime.combine(moment, time.min)
    return moment if moment.tzinfo else moment.replace(tzinfo=PARIS)


def _deja_proposee(session: Session, dossier: str, type_: str) -> bool:
    """Une proposition par Candidature et par type, écartée ou non : l'assistant ne revient
    pas sur une décision de Théo."""
    return (
        session.scalar(
            select(PropositionEnBase.id).where(
                PropositionEnBase.dossier == dossier, PropositionEnBase.type == type_
            )
        )
        is not None
    )


def ecarter_proposition(session: Session, proposition_id: int, horloge: Horloge) -> None:
    """Écarte la proposition : rien n'est écrit dans le Dépôt emploi. Lève `PropositionInconnue`
    ou `PropositionDejaTraitee`. L'appelant valide la session."""
    ligne = _ligne_en_attente(session, proposition_id)
    ligne.statut = "ecartee"
    ligne.traitee_le = horloge.maintenant()


_TRANSITION_DU_TYPE: dict[str, EtatCandidature] = {
    "sans_reponse": "sans_reponse",
    "abandon": "abandonnee",
}


def proposer_entretien(
    session: Session,
    dossier: str,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> PropositionResumee:
    """Propose d'enregistrer un Entretien (annoncé par un email relevé, par exemple), avec la
    date et le type que l'email laisse deviner, que Théo corrige à la confirmation."""
    ligne = _creer(session, dossier, "entretien", horloge)
    ligne.date_entretien = date_entretien
    ligne.type_entretien = type_entretien
    return _resume(ligne)


def confirmer_proposition(
    session: Session,
    depot: Depot,
    proposition_id: int,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> None:
    """Confirme la proposition : la transition qu'elle porte est appliquée par le service Dépôt.

    Lève `PropositionInconnue`, `PropositionDejaTraitee`, ou les erreurs d'écriture du Dépôt
    (`EcritureRefusee` si la Candidature a changé d'état depuis la proposition) : dans ce cas la
    proposition reste en attente. Un Entretien exige sa date et son type (saisis ici, ou
    proposés avec lui), sinon `SaisieIncomplete`. L'appelant valide la session.
    """
    ligne = _ligne_en_attente(session, proposition_id)
    if ligne.type == "entretien":
        _confirmer_entretien(ligne, depot, horloge, date_entretien, type_entretien)
    vers = _TRANSITION_DU_TYPE.get(ligne.type)
    if vers is not None:
        depot.appliquer_transition(
            ligne.dossier,
            Transition(vers=vers, date=horloge.aujourd_hui()),
        )
    ligne.statut = "confirmee"
    ligne.traitee_le = horloge.maintenant()


def _confirmer_entretien(
    ligne: PropositionEnBase,
    depot: Depot,
    horloge: Horloge,
    date_entretien: datetime | None,
    type_entretien: TypeEntretien | None,
) -> None:
    quand = date_entretien or (_instant(ligne.date_entretien) if ligne.date_entretien else None)
    genre = type_entretien or cast(TypeEntretien | None, ligne.type_entretien)
    if quand is None or genre is None:
        raise SaisieIncomplete("la date et le type de l'Entretien sont requis")
    suivi = depot.suivi(ligne.dossier)
    if suivi.etat != "en_entretien":
        depot.appliquer_transition(
            ligne.dossier, Transition(vers="en_entretien", date=horloge.aujourd_hui())
        )
    depot.ajouter_evenement(
        ligne.dossier, Evenement(date=quand, type="entretien", type_entretien=genre)
    )
    ligne.date_entretien = quand
    ligne.type_entretien = genre


def _ligne_en_attente(session: Session, proposition_id: int) -> PropositionEnBase:
    ligne = session.get(PropositionEnBase, proposition_id, with_for_update=True)
    if ligne is None:
        raise PropositionInconnue(proposition_id)
    if ligne.statut != "en_attente":
        raise PropositionDejaTraitee(proposition_id)
    return ligne


def lire_proposition(session: Session, proposition_id: int) -> PropositionResumee:
    """La proposition, quel que soit son statut ; lève `PropositionInconnue`."""
    ligne = session.get(PropositionEnBase, proposition_id)
    if ligne is None:
        raise PropositionInconnue(proposition_id)
    return _resume(ligne)


def lister_propositions(session: Session) -> list[PropositionResumee]:
    """Les propositions en attente, des plus anciennes aux plus récentes."""
    lignes = session.scalars(
        select(PropositionEnBase)
        .where(PropositionEnBase.statut == "en_attente")
        .order_by(PropositionEnBase.creee_le, PropositionEnBase.id)
    )
    return [_resume(ligne) for ligne in lignes]


def _creer(session: Session, dossier: str, type_: str, horloge: Horloge) -> PropositionEnBase:
    ligne = PropositionEnBase(
        dossier=dossier, type=type_, statut="en_attente", creee_le=horloge.maintenant()
    )
    session.add(ligne)
    session.flush()
    return ligne


def _resume(ligne: PropositionEnBase) -> PropositionResumee:
    return PropositionResumee(
        id=ligne.id,
        dossier=ligne.dossier,
        type=ligne.type,
        statut=ligne.statut,
        creee_le=ligne.creee_le,
        date_entretien=ligne.date_entretien,
        type_entretien=ligne.type_entretien,
    )
