"""Les suggestions de l'assistant : calcul des délais, file « À confirmer », confirmation.

Une suggestion ne change rien tant que l'utilisateur ne la confirme pas ; la confirmer passe par le
service Dépôt, seul écrivain du Dépôt emploi (ADR 0001).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import Envoi, Evenement, SuiviCandidature, TypeEntretien
from assistant_emploi.depot.port import Depot, EcritureRefusee, Transition
from assistant_emploi.horloge import PARIS, Horloge, en_utc
from assistant_emploi.jours_ouvres import ajouter_jours_ouvres
from assistant_emploi.suivi.etats import ETATS_OUVERTS, EtatCandidature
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


def _vaut_encore(type_: TypeSuggestion, suivi: SuiviCandidature) -> bool:
    """La suggestion tient pour l'état actuel de la Candidature (les délais ne comptent plus :
    ils ont été atteints à la création)."""
    return REGLES[type_].vaut_encore(suivi)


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
    Source. Appelée par le polling des Entreprises cibles (`collecte.polling`) après chaque lecture
    réussie et non vide d'un board, avec les Offres disparues de ce board. L'appelant valide la
    session."""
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


def rendre_caduques_abandons(session: Session, offre_ids: Iterable[int], horloge: Horloge) -> int:
    """Marque `caduque` la Suggestion d'abandon en attente des Candidatures de ces Offres, qui
    figurent de nouveau sur leur Source ; renvoie leur nombre. Une Suggestion confirmée ou
    écartée n'est pas touchée. L'appelant valide la session."""
    lignes = session.scalars(
        select(SuggestionEnBase)
        .join(CandidatureEnCache, CandidatureEnCache.dossier == SuggestionEnBase.dossier)
        .where(
            CandidatureEnCache.offre_id.in_(list(offre_ids)),
            SuggestionEnBase.type == "abandon",
            SuggestionEnBase.statut == "en_attente",
        )
    ).all()
    for ligne in lignes:
        _marquer_caduque(ligne, horloge)
    return len(lignes)


def _relancable(suivi: SuiviCandidature) -> bool:
    """Un contact à relancer, aucune réponse de l'employeur (un Entretien en est une), aucune
    Relance déjà faite."""
    return (
        suivi.etat in ("envoyee", "en_entretien")
        and bool(suivi.contacts)
        and not suivi.a_une_reponse
        and not suivi.a_ete_relancee
    )


TypeEvenementSuggere = Literal["accuse_reception", "profil_transmis", "reponse", "relance"]


@dataclass(frozen=True)
class RegleDeSuggestion:
    """Tout ce qui distingue un type de suggestion, en un seul endroit."""

    vaut_encore: Callable[[SuiviCandidature], bool]
    """Les états de la Candidature où la suggestion tient ; sinon elle est caduque."""
    transition: EtatCandidature | None = None
    """La transition que la confirmation applique."""
    evenement: TypeEvenementSuggere | None = None
    """L'événement que la confirmation ajoute au journal."""
    saisie_entretien: bool = False
    """La confirmation passe par la saisie de la date et du type d'un Entretien."""
    envoi_par_email: bool = False
    """La confirmation enregistre l'Envoi fait par email (`Depot.marquer_envoyee`)."""
    classe_email: str | None = None
    """La classe d'email reçu qui suggère ce type (le premier type valide l'emporte)."""
    sans_doublon: bool = False
    """Jamais deux fois : ni si l'événement est déjà au journal, ni si une suggestion du type
    attend déjà (un accusé de réception reçu en double)."""


def _dans(*etats: EtatCandidature) -> Callable[[SuiviCandidature], bool]:
    return lambda suivi: suivi.etat in etats


REGLES: dict[TypeSuggestion, RegleDeSuggestion] = {
    "relance": RegleDeSuggestion(_relancable, evenement="relance"),
    "sans_reponse": RegleDeSuggestion(
        lambda suivi: suivi.etat == "envoyee" and not suivi.a_une_reponse,
        transition="sans_reponse",
    ),
    "abandon": RegleDeSuggestion(_dans("en_preparation", "prete"), transition="abandonnee"),
    "reouverture": RegleDeSuggestion(
        _dans("sans_reponse"), saisie_entretien=True, classe_email="entretien"
    ),
    "entretien": RegleDeSuggestion(
        lambda suivi: True, saisie_entretien=True, classe_email="entretien"
    ),
    "refus": RegleDeSuggestion(_dans(*ETATS_OUVERTS), transition="refusee", classe_email="refus"),
    "reponse": RegleDeSuggestion(
        _dans(*ETATS_OUVERTS), evenement="reponse", classe_email="reponse"
    ),
    "accuse_reception": RegleDeSuggestion(
        _dans(*ETATS_OUVERTS),
        evenement="accuse_reception",
        classe_email="accuse_reception",
        sans_doublon=True,
    ),
    "profil_transmis": RegleDeSuggestion(
        _dans(*ETATS_OUVERTS), evenement="profil_transmis", classe_email="profil_transmis"
    ),
    "relance_detectee": RegleDeSuggestion(_dans(*ETATS_OUVERTS), evenement="relance"),
    "envoi_detecte": RegleDeSuggestion(_dans("prete"), envoi_par_email=True),
}
"""La règle de chaque type de suggestion. `entretien`, qui vaut pour tout état, vient après
`reouverture`, qui n'est valable que « sans réponse » : un Entretien proposé après le silence
rouvre la Candidature."""


def type_pour_email(classe: str, suivi: SuiviCandidature) -> TypeSuggestion | None:
    """Le type de suggestion qu'un email reçu de cette classe justifie pour la Candidature, s'il
    en justifie un : les états ouverts seulement, et sans doublon d'un événement déjà noté."""
    if suivi.etat not in ETATS_OUVERTS:
        return None
    for type_, regle in REGLES.items():
        if regle.classe_email != classe or not regle.vaut_encore(suivi):
            continue
        if regle.sans_doublon and any(e.type == regle.evenement for e in suivi.evenements):
            return None
        return type_
    return None


def _instant(moment: datetime) -> datetime:
    """Un instant sans fuseau (relu de SQLite) est à l'heure de Paris."""
    return moment if moment.tzinfo else moment.replace(tzinfo=PARIS)


def _deja_suggeree(session: Session, dossier: str, type_: TypeSuggestion) -> bool:
    """Une suggestion par Candidature et par type, écartée ou non : l'assistant ne revient
    pas sur une décision de l'utilisateur."""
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


def suggerer_entretien(
    session: Session,
    dossier: str,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> SuggestionResumee:
    """Suggère d'enregistrer un Entretien (annoncé par un email relevé, par exemple), avec la
    date et le type que l'email laisse deviner, que l'utilisateur corrige à la confirmation."""
    ligne = _creer(session, dossier, "entretien", horloge)
    ligne.date_entretien = date_entretien
    ligne.type_entretien = type_entretien
    return _resume(ligne)


def suggerer_depuis_email(
    session: Session,
    dossier: str,
    type_: TypeSuggestion,
    message: ExtraitMessage,
    message_id: int,
    horloge: Horloge,
    *,
    date_entretien: datetime | None = None,
    type_entretien: TypeEntretien | None = None,
) -> SuggestionResumee | None:
    """Suggère la transition ou l'événement qu'un email relevé annonce, avec la date et le type
    d'Entretien que l'email laisse deviner. La suggestion garde l'extrait de l'email. Une
    suggestion `sans_doublon` déjà en attente pour la Candidature n'est pas doublée : `None`.
    L'appelant valide la session."""
    if REGLES[type_].sans_doublon and session.scalar(
        select(SuggestionEnBase.id).where(
            SuggestionEnBase.dossier == dossier,
            SuggestionEnBase.type == type_,
            SuggestionEnBase.statut == "en_attente",
        )
    ):
        return None
    ligne = _creer(session, dossier, type_, horloge)
    ligne.message_id = message_id
    ligne.email_objet = message.objet
    ligne.email_expediteur = message.expediteur
    ligne.email_recu_le = message.recu_le
    ligne.date_entretien = date_entretien
    ligne.type_entretien = type_entretien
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
    saisi, ou la Relance que l'utilisateur a faite lui-même (événement `relance` du journal).

    Lève `SuggestionInconnue`, `SuggestionDejaTraitee`, `SuggestionCaduque` (la Candidature
    a changé d'état : la suggestion est marquée `caduque`, à valider par l'appelant, et rien
    n'est écrit), ou les erreurs d'écriture du Dépôt (la suggestion reste alors en attente).
    Un Entretien exige sa date et son type (saisis ici, ou proposés avec lui), sinon
    `SaisieIncomplete`. L'appelant valide la session.
    """
    ligne = _ligne_en_attente(session, suggestion_id)
    suivi = depot.suivi(ligne.dossier)
    if not _vaut_encore(ligne.type, suivi):
        _marquer_caduque(ligne, horloge)
        raise SuggestionCaduque(
            f"la Candidature a changé d'état : la suggestion « {ligne.type} » ne vaut plus"
        )
    regle = REGLES[ligne.type]
    jour = _jour(ligne, horloge)
    if regle.evenement:
        depot.ajouter_evenement(ligne.dossier, Evenement(date=jour, type=regle.evenement))
    if regle.envoi_par_email:
        # La Source d'un Envoi est celle de la Candidature (GLOSSARY.md), pas le moyen de l'envoi.
        depot.marquer_envoyee(ligne.dossier, Envoi(date=jour, source=suivi.offre.source))
    if regle.saisie_entretien:
        _confirmer_entretien(ligne, depot, jour, date_entretien, type_entretien)
    if regle.transition:
        depot.appliquer_transition(ligne.dossier, Transition(vers=regle.transition, date=jour))
    ligne.statut = "confirmee"
    ligne.traitee_le = horloge.maintenant()


def _jour(ligne: SuggestionEnBase, horloge: Horloge) -> date:
    """Le jour (heure de Paris) où l'email a été reçu ou envoyé ; sans email, aujourd'hui."""
    if ligne.email_recu_le is None:
        return horloge.aujourd_hui()
    return en_utc(ligne.email_recu_le).astimezone(PARIS).date()


def _confirmer_entretien(
    ligne: SuggestionEnBase,
    depot: Depot,
    jour: date,
    date_entretien: datetime | None,
    type_entretien: TypeEntretien | None,
) -> None:
    quand = date_entretien or (_instant(ligne.date_entretien) if ligne.date_entretien else None)
    type_confirme = type_entretien or ligne.type_entretien
    if quand is None or type_confirme is None:
        raise SaisieIncomplete("la date et le type de l'Entretien sont requis")
    suivi = depot.suivi(ligne.dossier)
    if suivi.etat != "en_entretien":
        depot.appliquer_transition(ligne.dossier, Transition(vers="en_entretien", date=jour))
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
        message=_extrait(ligne),
    )


def _extrait(ligne: SuggestionEnBase) -> ExtraitMessage | None:
    if ligne.email_objet is None or ligne.email_expediteur is None or ligne.email_recu_le is None:
        return None
    return ExtraitMessage(ligne.email_objet, ligne.email_expediteur, en_utc(ligne.email_recu_le))
