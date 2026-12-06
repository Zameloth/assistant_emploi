"""La détection des transitions : les messages relevés deviennent des Suggestions « À
confirmer », jamais une transition appliquée (ADR 0001 : seule la confirmation de Théo écrit
dans le Dépôt emploi)."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.llm import SocleLLM
from assistant_emploi.messagerie.classement import CandidatureVisee, Classement, ClasseurEmail
from assistant_emploi.messagerie.models import ClasseEmail, MessageReleve, RattachePar
from assistant_emploi.messagerie.port import ENVOYES
from assistant_emploi.messagerie.rattachement import Cible, rattacher_par_regles
from assistant_emploi.suivi.models import CandidatureEnCache, TypeSuggestion
from assistant_emploi.suivi.suggestions import suggerer_depuis_email

logger = logging.getLogger(__name__)

_A_DETECTER = ("a_traiter", "envoye")


@dataclass(frozen=True)
class _Message:
    id: int
    dossier: str
    expediteur: str
    destinataires: list[str]
    objet: str
    corps: str
    recu_le: datetime


@dataclass(frozen=True)
class _Verdict:
    """Ce que la détection a conclu d'un message."""

    dossier: str | None = None
    rattache_par: RattachePar | None = None
    classement: Classement | None = None
    type: TypeSuggestion | None = None


async def detecter_transitions(
    depot: Depot, engine: Engine, socle: SocleLLM, horloge: Horloge
) -> int:
    """Lit les messages relevés pas encore traités, un par transaction, et renvoie le nombre de
    Suggestions créées. Un message traité ne l'est plus jamais ; un échec du classement laisse
    le message à traiter à la prochaine détection."""
    messages = await asyncio.to_thread(_a_traiter, engine)
    if not messages:
        return 0
    cibles = await asyncio.to_thread(_cibles, depot, engine)
    classeur = ClasseurEmail(socle)
    creees = 0
    for message in messages:
        verdict = await _juger(message, cibles, classeur)
        creees += await asyncio.to_thread(_enregistrer, engine, horloge, message, verdict)
    return creees


def _a_traiter(engine: Engine) -> list[_Message]:
    with Session(engine) as session:
        lignes = session.scalars(
            select(MessageReleve)
            .where(MessageReleve.traite_le.is_(None), MessageReleve.statut.in_(_A_DETECTER))
            .order_by(MessageReleve.id)
        )
        return [
            _Message(
                m.id,
                m.dossier,
                m.expediteur,
                list(m.destinataires),
                m.objet,
                m.corps or "",
                m.recu_le if m.recu_le.tzinfo else m.recu_le.replace(tzinfo=UTC),
            )
            for m in lignes
        ]


def _cibles(depot: Depot, engine: Engine) -> list[Cible]:
    """Les Candidatures du Dépôt, avec l'entreprise normalisée du cache (à défaut, calculée : le
    cache peut retarder sur le Dépôt)."""
    with Session(engine) as session:
        normalisees = {
            dossier: nom
            for dossier, nom in session.execute(
                select(CandidatureEnCache.dossier, CandidatureEnCache.entreprise_normalisee)
            )
        }
    return [
        Cible(
            dossier,
            suivi.offre.entreprise,
            normalisees.get(dossier) or normaliser_entreprise(suivi.offre.entreprise),
            suivi,
        )
        for dossier, suivi in sorted(depot.suivis().items())
    ]


async def _juger(message: _Message, cibles: list[Cible], classeur: ClasseurEmail) -> _Verdict:
    if message.dossier == ENVOYES:
        return _juger_envoye(message, cibles)
    trouvees = rattacher_par_regles(
        [message.expediteur], f"{message.objet}\n{message.corps}", cibles
    )
    # Un seul candidat : les règles suffisent. Sinon l'étage triage départage les candidats des
    # règles, ou, faute de règle applicable, toutes les Candidatures envoyées.
    rattachee = trouvees[0] if len(trouvees) == 1 else None
    possibles = trouvees or [c for c in cibles if c.suivi.envoi is not None]
    if rattachee is None and not possibles:
        return _Verdict()
    classement = await classeur.classer(
        recu_le=message.recu_le,
        expediteur=message.expediteur,
        objet=message.objet,
        corps=message.corps,
        rattachee=_visee(rattachee) if rattachee else None,
        possibles=[_visee(c) for c in possibles],
    )
    par = "regle"
    if rattachee is None:
        rattachee = next((c for c in possibles if c.dossier == classement.dossier), None)
        par = "llm"
    if rattachee is None:
        return _Verdict(classement=classement)
    return _Verdict(
        rattachee.dossier, par, classement, _type_du_message_recu(classement, rattachee)
    )


def _juger_envoye(message: _Message, cibles: list[Cible]) -> _Verdict:
    """Un email envoyé à une Candidature se rattache par les règles seules. Avant l'Envoi
    (« prête ») il en est l'Envoi par email ; ensuite, une Relance, pourvu qu'il date d'après
    l'Envoi."""
    trouvees = rattacher_par_regles(
        message.destinataires,
        f"{message.objet}\n{message.corps}",
        [c for c in cibles if c.suivi.etat not in ("en_preparation", "abandonnee")],
    )
    if len(trouvees) != 1:
        return _Verdict()
    cible = trouvees[0]
    etat = cible.suivi.etat
    envoi = cible.date_envoi
    jour = message.recu_le.astimezone(PARIS).date()
    type_: TypeSuggestion | None = None
    if etat == "prete":
        type_ = "envoi_detecte"
    elif etat in ("envoyee", "en_entretien") and envoi is not None and jour > envoi:
        type_ = "relance_detectee"
    return _Verdict(cible.dossier, "regle", type=type_)


def _visee(cible: Cible) -> CandidatureVisee:
    return CandidatureVisee(cible.dossier, cible.entreprise, cible.suivi.offre.intitule)


_ETATS_OUVERTS = ("envoyee", "en_entretien", "sans_reponse")


def _type_du_message_recu(classement: Classement, cible: Cible) -> TypeSuggestion | None:
    """La suggestion qu'un email reçu justifie pour l'état de la Candidature, s'il en justifie
    une. Sur une Candidature « sans réponse », un Entretien proposé propose la réouverture."""
    suivi = cible.suivi
    if suivi.etat not in _ETATS_OUVERTS:
        return None
    match classement.classe:
        case "refus":
            return "refus"
        case "entretien":
            return "reouverture" if suivi.etat == "sans_reponse" else "entretien"
        case "reponse":
            return "reponse"
        case "accuse_reception":
            deja = any(e.type == "accuse_reception" for e in suivi.evenements)
            return None if deja else "accuse_reception"
        case "profil_transmis":
            return "profil_transmis"
    return None


def _enregistrer(engine: Engine, horloge: Horloge, message: _Message, verdict: _Verdict) -> int:
    with Session(engine) as session, session.begin():
        ligne = session.get(MessageReleve, message.id, with_for_update=True)
        assert ligne is not None
        if ligne.traite_le is not None:
            return 0
        ligne.traite_le = horloge.maintenant()
        ligne.dossier_rattache = verdict.dossier
        ligne.rattache_par = verdict.rattache_par
        ligne.classe = verdict.classement.classe if verdict.classement else None
        if verdict.dossier is None or verdict.type is None:
            return 0
        classement = verdict.classement
        suggerer_depuis_email(
            session,
            verdict.dossier,
            verdict.type,
            message.id,
            horloge,
            date_entretien=classement.date_entretien if classement else None,
            type_entretien=classement.type_entretien if classement else None,
        )
        return 1


@dataclass(frozen=True)
class MessageNonRattache:
    """Un email reçu que la détection n'a pu rattacher à aucune Candidature."""

    id: int
    objet: str
    expediteur: str
    recu_le: datetime
    classe: ClasseEmail | None


def lister_non_rattaches(session: Session, limite: int = 50) -> list[MessageNonRattache]:
    """Les emails reçus déjà lus par la détection et rattachés à aucune Candidature, du plus
    récent au plus ancien : visibles comme tels, sans suggestion."""
    lignes = session.scalars(
        select(MessageReleve)
        .where(
            MessageReleve.statut == "a_traiter",
            MessageReleve.traite_le.is_not(None),
            MessageReleve.dossier_rattache.is_(None),
        )
        .order_by(MessageReleve.recu_le.desc(), MessageReleve.id.desc())
        .limit(limite)
    )
    return [
        MessageNonRattache(
            m.id,
            m.objet,
            m.expediteur,
            m.recu_le if m.recu_le.tzinfo else m.recu_le.replace(tzinfo=UTC),
            m.classe,
        )
        for m in lignes
    ]
