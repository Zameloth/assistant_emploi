"""La détection des transitions : les messages relevés deviennent des Suggestions « À
confirmer », jamais une transition appliquée (ADR 0001 : seule la confirmation de l'utilisateur
écrit dans le Dépôt emploi)."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, exists, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import PARIS, Horloge, en_utc
from assistant_emploi.llm import SocleLLM
from assistant_emploi.messagerie.classement import CandidatureVisee, Classement, ClasseurEmail
from assistant_emploi.messagerie.models import (
    ClasseEmail,
    EcartDetection,
    MessageReleve,
    RattachePar,
)
from assistant_emploi.messagerie.port import ENVOYES
from assistant_emploi.messagerie.rattachement import Cible, rattacher_par_regles
from assistant_emploi.suivi.models import CandidatureEnCache, SuggestionEnBase, TypeSuggestion
from assistant_emploi.suivi.suggestions import (
    REGLES,
    ExtraitMessage,
    suggerer_depuis_email,
    type_pour_email,
)

logger = logging.getLogger(__name__)

_A_DETECTER = ("a_traiter", "envoye")
ESSAIS_MAX = 3
"""Au bout de ce nombre d'échecs du classement, un message est laissé sans suite : il ne bloque
plus les suivants."""
FENETRE_PREMIER_PASSAGE = timedelta(days=7)
"""Au premier passage, seuls les messages de moins de 7 jours sont lus (comme le premier passage
du polling des Entreprises cibles) : la boîte relevée remonte souvent bien plus loin."""
CLASSES_DE_REPONSE: tuple[ClasseEmail, ...] = ("refus", "entretien", "reponse")
"""Les classes d'email reçu qui sont une réponse de l'employeur (un accusé de réception,
automatique, n'en est pas une)."""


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
    Suggestions créées. Un message traité ne l'est plus jamais. Un échec du classement est
    journalisé et compté sur le message, sans arrêter les autres ; au bout de `ESSAIS_MAX`
    échecs il est laissé sans suite, visible. Au tout premier passage, les messages de plus de
    `FENETRE_PREMIER_PASSAGE` sont clos sans être lus."""
    premier_passage = await asyncio.to_thread(_premier_passage, engine)
    messages = await asyncio.to_thread(_a_traiter, engine)
    if not messages:
        return 0
    cibles = await asyncio.to_thread(_cibles, depot, engine)
    classeur = ClasseurEmail(socle)
    maintenant = horloge.maintenant()
    creees = 0
    for message in messages:
        if premier_passage and message.recu_le < maintenant - FENETRE_PREMIER_PASSAGE:
            await asyncio.to_thread(
                _clore, engine, horloge, message.id, "anterieur_au_premier_passage"
            )
            continue
        try:
            verdict = await _juger(message, cibles, classeur, engine)
            creees += await asyncio.to_thread(_enregistrer, engine, horloge, message, verdict)
        except Exception:
            logger.exception(
                "Détection : le message %s (%r) n'a pas pu être lu", message.id, message.objet
            )
            await asyncio.to_thread(_noter_echec, engine, horloge, message.id)
    return creees


def _premier_passage(engine: Engine) -> bool:
    with Session(engine) as session:
        return session.scalar(select(exists().where(MessageReleve.traite_le.is_not(None)))) is False


def _clore(engine: Engine, horloge: Horloge, message_id: int, ecart: EcartDetection) -> None:
    with Session(engine) as session, session.begin():
        ligne = session.get(MessageReleve, message_id, with_for_update=True)
        if ligne is not None and ligne.traite_le is None:
            ligne.traite_le = horloge.maintenant()
            ligne.ecart_detection = ecart


def _noter_echec(engine: Engine, horloge: Horloge, message_id: int) -> None:
    with Session(engine) as session, session.begin():
        ligne = session.get(MessageReleve, message_id, with_for_update=True)
        if ligne is None or ligne.traite_le is not None:
            return
        ligne.echecs_detection += 1
        if ligne.echecs_detection >= ESSAIS_MAX:
            ligne.traite_le = horloge.maintenant()
            ligne.ecart_detection = "classement_en_echec"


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
                en_utc(m.recu_le),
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


async def _juger(
    message: _Message, cibles: list[Cible], classeur: ClasseurEmail, engine: Engine
) -> _Verdict:
    if message.dossier == ENVOYES:
        return await asyncio.to_thread(_juger_envoye, message, cibles, engine)
    # Reçu : le nom de l'entreprise dans l'objet est une règle ; dans le corps seul, c'est à
    # l'étage triage de dire s'il s'agit bien d'elle.
    trouvees = rattacher_par_regles([message.expediteur], message.objet, cibles)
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
    par: RattachePar = "regle"
    if rattachee is None:
        rattachee = next((c for c in possibles if c.dossier == classement.dossier), None)
        par = "llm"
    if rattachee is None:
        return _Verdict(classement=classement)
    return _Verdict(
        rattachee.dossier,
        par,
        classement,
        type_pour_email(classement.classe, rattachee.suivi),
    )


def _juger_envoye(message: _Message, cibles: list[Cible], engine: Engine) -> _Verdict:
    """Un email envoyé se rattache par son seul destinataire (contact du suivi ou domaine de
    l'entreprise), jamais par un nom cité dans l'objet ou le corps : un message à un proche qui
    parle de l'entreprise n'est pas pour elle. Avant l'Envoi (« prête ») il en est l'Envoi par
    email. Ensuite c'est une Relance, tant que l'employeur n'a pas répondu : une réponse reçue
    avant cet email (événement `reponse` ou `entretien` du journal, ou email reçu rattaché et
    classé refus, entretien ou réponse) en fait un échange, sans suggestion."""
    trouvees = rattacher_par_regles(
        message.destinataires,
        None,
        [c for c in cibles if c.suivi.etat not in ("en_preparation", "abandonnee")],
    )
    if len(trouvees) != 1:
        return _Verdict()
    cible = trouvees[0]
    suivi = cible.suivi
    jour = message.recu_le.astimezone(PARIS).date()
    type_: TypeSuggestion | None = None
    if suivi.etat == "prete":
        type_ = "envoi_detecte"
    elif (
        REGLES["relance_detectee"].vaut_encore(suivi)
        and cible.date_envoi is not None
        and jour > cible.date_envoi
        and not suivi.a_une_reponse
        and not _reponse_recue_avant(engine, cible.dossier, message.recu_le)
    ):
        type_ = "relance_detectee"
    return _Verdict(cible.dossier, "regle", type=type_)


def _reponse_recue_avant(engine: Engine, dossier: str, avant: datetime) -> bool:
    with Session(engine) as session:
        recus = session.scalars(
            select(MessageReleve.recu_le).where(
                MessageReleve.statut == "a_traiter",
                MessageReleve.dossier_rattache == dossier,
                MessageReleve.classe.in_(CLASSES_DE_REPONSE),
            )
        )
        return any(en_utc(recu) < avant for recu in recus)


def _visee(cible: Cible) -> CandidatureVisee:
    return CandidatureVisee(cible.dossier, cible.entreprise, cible.suivi.offre.intitule)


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
        creee = suggerer_depuis_email(
            session,
            verdict.dossier,
            verdict.type,
            ExtraitMessage(message.objet, message.expediteur, message.recu_le),
            message.id,
            horloge,
            date_entretien=classement.date_entretien if classement else None,
            type_entretien=classement.type_entretien if classement else None,
        )
        return 0 if creee is None else 1


@dataclass(frozen=True)
class MessageSansSuite:
    """Un email reçu que la détection a lu sans en tirer de suggestion : rattaché à aucune
    Candidature, rattaché à une Candidature close, sans rien à confirmer, ou resté illisible."""

    id: int
    objet: str
    expediteur: str
    recu_le: datetime
    classe: ClasseEmail | None
    dossier: str | None
    """La Candidature à laquelle il est rattaché, s'il l'est."""
    entreprise: str | None


def lister_sans_suite(session: Session, limite: int = 50) -> list[MessageSansSuite]:
    """Les emails reçus déjà lus, sans suggestion (ni en attente, ni traitée), du plus récent au
    plus ancien. Ceux d'avant le premier passage de la détection n'y sont jamais."""
    lignes = session.execute(
        select(MessageReleve, CandidatureEnCache.entreprise)
        .outerjoin(CandidatureEnCache, CandidatureEnCache.dossier == MessageReleve.dossier_rattache)
        .where(
            MessageReleve.statut == "a_traiter",
            MessageReleve.traite_le.is_not(None),
            MessageReleve.ecart_detection.is_(None)
            | (MessageReleve.ecart_detection == "classement_en_echec"),
            ~exists().where(SuggestionEnBase.message_id == MessageReleve.id),
        )
        .order_by(MessageReleve.recu_le.desc(), MessageReleve.id.desc())
        .limit(limite)
    )
    return [
        MessageSansSuite(
            m.id, m.objet, m.expediteur, en_utc(m.recu_le), m.classe, m.dossier_rattache, entreprise
        )
        for m, entreprise in lignes
    ]
