"""Les suggestions de l'assistant : calcul des délais, file « À confirmer », confirmation.

Une suggestion ne change rien tant que Théo ne la confirme pas ; la confirmer passe par le
service Dépôt, seul écrivain du Dépôt emploi (ADR 0001).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import Evenement, SuiviCandidature, TypeEntretien
from assistant_emploi.depot.port import Depot, EcritureRefusee, Transition
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.jours_ouvres import ajouter_jours_ouvres
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.suivi.etats import EtatCandidature
from assistant_emploi.suivi.models import (
    CandidatureEnCache,
    StatutSuggestion,
    SuggestionEnBase,
    TypeSuggestion,
)


class SuggestionInconnue(LookupError):
    """Aucune suggestion de cet identifiant."""


class SuggestionDejaTraitee(ValueError):
    """La suggestion a déjà été confirmée ou écartée."""


class SuggestionCaduque(EcritureRefusee):
    """La Candidature a changé d'état depuis la suggestion, qui ne vaut plus : elle est
    marquée `caduque`."""


class SaisieIncomplete(ValueError):
    """La confirmation d'un Entretien exige sa date et son type."""


@dataclass(frozen=True)
class ExtraitMessage:
    """Ce que À confirmer montre de l'email d'où vient une suggestion."""

    objet: str
    expediteur: str
    recu_le: datetime
    destinataires: list[str]


@dataclass(frozen=True)
class SuggestionResumee:
    id: int
    dossier: str
    type: TypeSuggestion
    statut: StatutSuggestion
    creee_le: datetime
    date_entretien: datetime | None
    type_entretien: TypeEntretien | None
    message: ExtraitMessage | None = None


def actualiser_suggestions(depot: Depot, engine: Engine, horloge: Horloge) -> int:
    """Marque caduques les suggestions qui ne tiennent plus, puis calcule et enregistre celles
    que les délais rendent dues, en une transaction ; renvoie le nombre de nouvelles."""
    with Session(engine) as session, session.begin():
        marquer_caduques(session, depot, horloge)
        return len(calculer_suggestions(session, depot, horloge))


def marquer_caduques(session: Session, depot: Depot, horloge: Horloge) -> int:
    """Marque `caduque` chaque suggestion en attente que l'état actuel de sa Candidature (ou
    sa disparition du Dépôt) ne justifie plus ; renvoie leur nombre."""
    suivis = depot.suivis()
    lignes = session.scalars(
        select(SuggestionEnBase).where(SuggestionEnBase.statut == "en_attente")
    ).all()
    caduques = [
        ligne
        for ligne in lignes
        if (suivi := suivis.get(ligne.dossier)) is None or not _vaut_encore(ligne.type, suivi)
    ]
    for ligne in caduques:
        _marquer_caduque(ligne, horloge)
    return len(caduques)


def _marquer_caduque(ligne: SuggestionEnBase, horloge: Horloge) -> None:
    ligne.statut = "caduque"
    ligne.traitee_le = horloge.maintenant()


_ETATS_OUVERTS = ("envoyee", "en_entretien", "sans_reponse")
"""Les états où un email de l'employeur a encore un sens (une Issue définitive n'en a plus)."""


def _vaut_encore(type_: TypeSuggestion, suivi: SuiviCandidature) -> bool:
    """La suggestion tient pour l'état actuel de la Candidature (les délais ne comptent plus :
    ils ont été atteints à la création)."""
    if type_ == "sans_reponse":
        return suivi.etat == "envoyee" and not suivi.a_une_reponse
    if type_ == "abandon":
        return suivi.etat in ("en_preparation", "prete")
    if type_ == "relance":
        return _relancable(suivi)
    if type_ in ("refus", "reponse", "accuse_reception", "profil_transmis"):
        return suivi.etat in _ETATS_OUVERTS
    if type_ == "reouverture":
        return suivi.etat == "sans_reponse"
    if type_ == "relance_detectee":
        return suivi.etat in ("envoyee", "en_entretien")
    if type_ == "envoi_detecte":
        return suivi.etat == "prete"
    return True


def calculer_suggestions(
    session: Session, depot: Depot, horloge: Horloge
) -> list[SuggestionResumee]:
    """Crée les suggestions que les délais d'`attentes.yaml` rendent dues ; renvoie les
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
            and _relancable(suivi)
            and not _deja_suggeree(session, dossier, "relance")
        ):
            creees.append(_creer(session, dossier, "relance", horloge))
        if (
            suivi.etat == "envoyee"
            and suivi.envoi.date + timedelta(days=delais.sans_reponse_jours) <= aujourd_hui
            and not suivi.a_une_reponse
            and not _deja_suggeree(session, dossier, "sans_reponse")
        ):
            creees.append(_creer(session, dossier, "sans_reponse", horloge))
    return [_resume(ligne) for ligne in creees]


def suggerer_abandons(
    session: Session, offre_ids: Iterable[int], horloge: Horloge
) -> list[SuggestionResumee]:
    """Suggère l'abandon des Candidatures encore avant l'Envoi dont l'Offre a disparu de sa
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
        if not _deja_suggeree(session, dossier, "abandon")
    ]
    return [_resume(ligne) for ligne in creees]


def _relancable(suivi: SuiviCandidature) -> bool:
    """Un contact à relancer, aucune réponse de l'employeur (un Entretien en est une), aucune
    Relance déjà faite."""
    return (
        suivi.etat in ("envoyee", "en_entretien")
        and bool(suivi.contacts)
        and not suivi.a_une_reponse
        and not suivi.a_ete_relancee
    )


def _instant(moment: datetime) -> datetime:
    """Un instant sans fuseau (relu de SQLite) est à l'heure de Paris."""
    return moment if moment.tzinfo else moment.replace(tzinfo=PARIS)


def _deja_suggeree(session: Session, dossier: str, type_: TypeSuggestion) -> bool:
    """Une suggestion par Candidature et par type, écartée ou non : l'assistant ne revient
    pas sur une décision de Théo."""
    return (
        session.scalar(
            select(SuggestionEnBase.id).where(
                SuggestionEnBase.dossier == dossier, SuggestionEnBase.type == type_
            )
        )
        is not None
    )


def ecarter_suggestion(session: Session, suggestion_id: int, horloge: Horloge) -> None:
    """Écarte la suggestion : rien n'est écrit dans le Dépôt emploi. Lève `SuggestionInconnue`
    ou `SuggestionDejaTraitee`. L'appelant valide la session."""
    ligne = _ligne_en_attente(session, suggestion_id)
    ligne.statut = "ecartee"
    ligne.traitee_le = horloge.maintenant()


_TRANSITION_DU_TYPE: dict[TypeSuggestion, EtatCandidature] = {
    "sans_reponse": "sans_reponse",
    "abandon": "abandonnee",
    "refus": "refusee",
}

_EVENEMENT_DE_L_EMAIL: dict[
    TypeSuggestion, Literal["accuse_reception", "profil_transmis", "reponse", "relance"]
] = {
    "accuse_reception": "accuse_reception",
    "profil_transmis": "profil_transmis",
    "reponse": "reponse",
    "relance_detectee": "relance",
}
"""L'événement du journal qu'une suggestion venue d'un email ajoute, daté du jour de l'email."""


def suggerer_entretien(
    session: Session,
    dossier: str,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> SuggestionResumee:
    """Suggère d'enregistrer un Entretien (annoncé par un email relevé, par exemple), avec la
    date et le type que l'email laisse deviner, que Théo corrige à la confirmation."""
    ligne = _creer(session, dossier, "entretien", horloge)
    ligne.date_entretien = date_entretien
    ligne.type_entretien = type_entretien
    return _resume(ligne)


def suggerer_depuis_email(
    session: Session,
    dossier: str,
    type_: TypeSuggestion,
    message_id: int,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> SuggestionResumee:
    """Suggère la transition ou l'événement qu'un email relevé annonce, avec la date et le type
    d'Entretien que l'email laisse deviner. Une suggestion par email : la détection ne lit
    jamais deux fois le même message. L'appelant valide la session."""
    ligne = _creer(session, dossier, type_, horloge)
    ligne.message_id = message_id
    ligne.date_entretien = date_entretien
    ligne.type_entretien = type_entretien
    session.flush()
    session.refresh(ligne)
    return _resume(ligne)


def confirmer_suggestion(
    session: Session,
    depot: Depot,
    suggestion_id: int,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> None:
    """Confirme la suggestion par le service Dépôt : la transition qu'elle porte, l'Entretien
    saisi, ou la Relance que Théo a faite lui-même (événement `relance` du journal).

    Lève `SuggestionInconnue`, `SuggestionDejaTraitee`, `SuggestionCaduque` (la Candidature
    a changé d'état : la suggestion est marquée `caduque`, à valider par l'appelant, et rien
    n'est écrit), ou les erreurs d'écriture du Dépôt (la suggestion reste alors en attente).
    Un Entretien exige sa date et son type (saisis ici, ou proposés avec lui), sinon
    `SaisieIncomplete`. L'appelant valide la session.
    """
    ligne = _ligne_en_attente(session, suggestion_id)
    if not _vaut_encore(ligne.type, depot.suivi(ligne.dossier)):
        _marquer_caduque(ligne, horloge)
        raise SuggestionCaduque(
            f"la Candidature a changé d'état : la suggestion « {ligne.type} » ne vaut plus"
        )
    if ligne.type == "relance":
        depot.ajouter_evenement(
            ligne.dossier, Evenement(date=horloge.aujourd_hui(), type="relance")
        )
    if ligne.type in _EVENEMENT_DE_L_EMAIL:
        depot.ajouter_evenement(
            ligne.dossier,
            Evenement(date=_jour_de_l_email(ligne), type=_EVENEMENT_DE_L_EMAIL[ligne.type]),
        )
    if ligne.type == "envoi_detecte":
        depot.enregistrer_envoi_par_email(ligne.dossier, _jour_de_l_email(ligne))
    if ligne.type in ("entretien", "reouverture"):
        _confirmer_entretien(ligne, depot, horloge, date_entretien, type_entretien)
    vers = _TRANSITION_DU_TYPE.get(ligne.type)
    if vers is not None:
        depot.appliquer_transition(
            ligne.dossier,
            Transition(vers=vers, date=horloge.aujourd_hui()),
        )
    ligne.statut = "confirmee"
    ligne.traitee_le = horloge.maintenant()


def _jour_de_l_email(ligne: SuggestionEnBase) -> date:
    """Le jour (heure de Paris) où l'email a été reçu ou envoyé."""
    assert ligne.message is not None, "une suggestion d'email garde son message"
    recu_le = _extrait(ligne.message)
    assert recu_le is not None
    return recu_le.recu_le.astimezone(PARIS).date()


def _confirmer_entretien(
    ligne: SuggestionEnBase,
    depot: Depot,
    horloge: Horloge,
    date_entretien: datetime | None,
    type_entretien: TypeEntretien | None,
) -> None:
    quand = date_entretien or (_instant(ligne.date_entretien) if ligne.date_entretien else None)
    type_confirme = type_entretien or ligne.type_entretien
    if quand is None or type_confirme is None:
        raise SaisieIncomplete("la date et le type de l'Entretien sont requis")
    suivi = depot.suivi(ligne.dossier)
    if suivi.etat != "en_entretien":
        depot.appliquer_transition(
            ligne.dossier, Transition(vers="en_entretien", date=horloge.aujourd_hui())
        )
    depot.ajouter_evenement(
        ligne.dossier, Evenement(date=quand, type="entretien", type_entretien=type_confirme)
    )
    ligne.date_entretien = quand
    ligne.type_entretien = type_confirme


def _ligne_en_attente(session: Session, suggestion_id: int) -> SuggestionEnBase:
    ligne = session.get(SuggestionEnBase, suggestion_id, with_for_update=True)
    if ligne is None:
        raise SuggestionInconnue(suggestion_id)
    if ligne.statut != "en_attente":
        raise SuggestionDejaTraitee(suggestion_id)
    return ligne


def lire_suggestion(session: Session, suggestion_id: int) -> SuggestionResumee:
    """La suggestion, quel que soit son statut ; lève `SuggestionInconnue`."""
    ligne = session.get(SuggestionEnBase, suggestion_id)
    if ligne is None:
        raise SuggestionInconnue(suggestion_id)
    return _resume(ligne)


def lister_suggestions(session: Session, dossier: str | None = None) -> list[SuggestionResumee]:
    """Les suggestions en attente (celles d'une Candidature si `dossier` est donné), des plus
    anciennes aux plus récentes."""
    requete = select(SuggestionEnBase).where(SuggestionEnBase.statut == "en_attente")
    if dossier is not None:
        requete = requete.where(SuggestionEnBase.dossier == dossier)
    lignes = session.scalars(requete.order_by(SuggestionEnBase.creee_le, SuggestionEnBase.id))
    return [_resume(ligne) for ligne in lignes]


def _creer(
    session: Session, dossier: str, type_: TypeSuggestion, horloge: Horloge
) -> SuggestionEnBase:
    ligne = SuggestionEnBase(
        dossier=dossier, type=type_, statut="en_attente", creee_le=horloge.maintenant()
    )
    session.add(ligne)
    session.flush()
    return ligne


def _resume(ligne: SuggestionEnBase) -> SuggestionResumee:
    return SuggestionResumee(
        id=ligne.id,
        dossier=ligne.dossier,
        type=ligne.type,
        statut=ligne.statut,
        creee_le=_instant(ligne.creee_le),
        date_entretien=_instant(ligne.date_entretien) if ligne.date_entretien else None,
        type_entretien=ligne.type_entretien,
        message=_extrait(ligne.message),
    )


def _extrait(message: MessageReleve | None) -> ExtraitMessage | None:
    if message is None:
        return None
    return ExtraitMessage(
        objet=message.objet,
        expediteur=message.expediteur,
        recu_le=message.recu_le if message.recu_le.tzinfo else message.recu_le.replace(tzinfo=UTC),
        destinataires=list(message.destinataires),
    )
