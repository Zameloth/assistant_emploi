"""La lecture des alertes : chaque email d'alerte relevé devient des Offres et des Apparitions.

Usage, depuis le travail `collecte.lecture_alertes` (mis en file à la fin de chaque Relève qui a
stocké des emails d'alerte) :

    lire_alertes(engine, horloge, mettre_en_file=en_file)
    # `en_file` reçoit, message par message, les Offres créées à évaluer, sitôt commitées

Seuls les messages de `Folders/Alertes` en attente de lecture sont lus. Le lecteur est choisi par
l'expéditeur exact (`LECTEURS`) et appelé hors de toute transaction, comme la résolution des liens
de suivi de ses Offres (`LiensDeSuivi` : HelloWork, WTTJ, Thales, TotalEnergies) ; puis une
transaction courte par message enregistre ses Offres et son statut de fin de lecture ensemble : un
message en erreur n'a laissé aucune Apparition, et le lire à nouveau n'en double aucune.
"""

import logging
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.alertes.credit_agricole import lire_credit_agricole
from assistant_emploi.collecte.alertes.francetravail import lire_francetravail
from assistant_emploi.collecte.alertes.hellowork import lire_hellowork
from assistant_emploi.collecte.alertes.indeed import lire_indeed
from assistant_emploi.collecte.alertes.lecteur import (
    CartesLues,
    LireAlerte,
    MessageAlerte,
    OffreVue,
)
from assistant_emploi.collecte.alertes.liens import (
    LienIndisponible,
    LiensDeSuivi,
    hote_du_lien,
    liens_de_suivi_en_cache,
)
from assistant_emploi.collecte.alertes.linkedin import lire_linkedin
from assistant_emploi.collecte.alertes.loreal import lire_loreal
from assistant_emploi.collecte.alertes.orange import lire_orange
from assistant_emploi.collecte.alertes.thales import lire_thales
from assistant_emploi.collecte.alertes.totalenergies import lire_totalenergies
from assistant_emploi.collecte.alertes.wttj import lire_wttj
from assistant_emploi.collecte.ats.texte import extraire_ville, lieu_hors_france
from assistant_emploi.collecte.dedup import FENETRE_PAR_DEFAUT
from assistant_emploi.collecte.polling import DELAI_PREMIER_PASSAGE
from assistant_emploi.collecte.service import Result, enregistrer_offre
from assistant_emploi.evaluation.alerte_aveugle import tirer_pour_l_aveugle
from assistant_emploi.horloge import Horloge, en_utc
from assistant_emploi.messagerie.models import MessageReleve, StatutMessage
from assistant_emploi.messagerie.port import ALERTES
from assistant_emploi.messagerie.releve import premiere_releve_apres

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Lecteur:
    source: str
    """La Source des Apparitions que crée le lecteur (`linkedin`, `indeed`…)."""
    lire: LireAlerte
    champs_requis: tuple[str, ...] = ("entreprise", "titre")
    """Ce qu'une Offre vue doit porter pour être créée (voir `enregistrer_offre`). France Travail
    relaie l'Offre d'un partenaire et ne le nomme pas toujours : il n'exige que le titre. Une Offre
    sans entreprise n'a pas de clé floue : seul son ID la rapproche d'une autre."""


LECTEURS: Final[Mapping[str, Lecteur]] = {
    "jobalerts-noreply@linkedin.com": Lecteur("linkedin", lire_linkedin),
    "donotreply@jobalert.indeed.com": Lecteur("indeed", lire_indeed),
    # Les alertes et les recommandations sur le profil, au même gabarit.
    "alerte@emails.hellowork.com": Lecteur("hellowork", lire_hellowork),
    "notification@emails.hellowork.com": Lecteur("hellowork", lire_hellowork),
    "nepasrepondre@offre.francetravail.fr": Lecteur(
        "francetravail", lire_francetravail, champs_requis=("titre",)
    ),
    # Les entreprises suivies ; le lien de suivi SendGrid de chaque Offre passe par `LiensDeSuivi`.
    "alerts@welcometothejungle.com": Lecteur("wttj", lire_wttj),
    # Les alertes des sites carrière de cinq grands groupes ; seules Thales et TotalEnergies, dont
    # l'email ne porte pas la référence des Offres, passent par `LiensDeSuivi`.
    "jobs@careeralert.orange.com": Lecteur("orange", lire_orange),
    "groupecreditagricole@profils.org": Lecteur("credit_agricole", lire_credit_agricole),
    "no-reply@tbjobalerts.com": Lecteur("loreal", lire_loreal),
    "opportunities@careeralerts.thalesgroup.com": Lecteur("thales", lire_thales),
    "careers-jobposting@mail02.totalenergies.com": Lecteur("totalenergies", lire_totalenergies),
}
"""Le lecteur de chaque expéditeur d'alertes, par adresse exacte (en minuscules). Un expéditeur
absent, inconnu ou sans intérêt (`EXPEDITEURS_SANS_INTERET`), laisse son message `sans_lecteur`."""


EXPEDITEURS_SANS_INTERET: Final[frozenset[str]] = frozenset(
    {
        # Les recommandations Indeed, sans ID stable.
        "donotreply@match.indeed.com",
        "no-reply@indeed.com",
        # France Travail : enquêtes, actualisation et annonces, courriers de l'espace personnel.
        "enquetefrancetravail@satisfaction.francetravail.fr",
        "nepasrepondre@email.francetravail.fr",
        "nepasrepondre@message.francetravail.fr",
        # Le vivier de talents, sans Offre ; les alertes viennent de `no-reply@tbjobalerts.com`.
        "noreply@careers.loreal-group.com",
    }
)
"""Les expéditeurs connus sans intérêt (en minuscules) : leurs emails sans lecteur ne comptent pas
dans `/metrics`, donc n'alertent pas (rien à voir avec `MESSAGERIE_EXPEDITEURS_ECARTES`, le
filtre de la boîte de réception). Tout autre expéditeur sans lecteur est à lire ou à ajouter
ici."""


DELAI_ALERTE_RECENTE = DELAI_PREMIER_PASSAGE
"""Les Offres nouvelles d'un email d'alerte plus ancien (l'historique de `Folders/Alertes` relevé
au premier déploiement, ou après une longue panne) sont enregistrées, pour être reconnues
ensuite, sans partir en Adéquation : la même limite qu'au premier passage du polling."""


ALERTE_ANCIENNE = "alerte de plus de 7 jours"
"""Le motif d'écart d'une Offre nouvelle vue dans un email plus ancien que `DELAI_ALERTE_RECENTE` ;
le seul qu'un email récent qui la montre à nouveau efface (« hors France » reste)."""


def _en_attente():
    return select(MessageReleve.id).where(
        MessageReleve.dossier == ALERTES, MessageReleve.statut == "en_attente_de_lecture"
    )


def alertes_en_attente(engine: Engine) -> bool:
    """Vrai s'il reste des emails d'alerte à lire, relevés par cette Relève ou une précédente."""
    with Session(engine) as session:
        return session.scalar(_en_attente().limit(1)) is not None


def lire_alertes(
    engine: Engine,
    horloge: Horloge,
    *,
    mettre_en_file: Callable[[list[int]], None] = lambda _: None,
    lecteurs: Mapping[str, Lecteur] = LECTEURS,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
    liens: LiensDeSuivi | None = None,
) -> list[int]:
    """Lit chaque email d'alerte en attente de lecture et renvoie les Offres mises en file.

    Chaque Offre vue passe par `enregistrer_offre` (Source du lecteur, vue à la date du message).
    Une Offre nouvelle dont le lieu est clairement hors de France, ou vue dans un email de plus
    de `DELAI_ALERTE_RECENTE`, est enregistrée avec son motif (`ecartee_du_pre_tri`) sans être
    tirée pour l'aveugle ni mise en file ; les autres sont tirées, puis partent en Adéquation par
    `mettre_en_file`, après le commit de leur message.

    Fin de lecture du message : `lu` (avec ses Offres vues et nouvelles, et ses cartes
    ignorées), `sans_lecteur`, ou `en_erreur` si le lecteur lève (`AucuneOffre` : aucune carte
    reconnue, gabarit changé ?) ; l'erreur d'un message n'arrête pas la lecture des suivants. Un
    email reconnu sans Offre à lire (que des annonces sponsorisées) est `lu`, avec zéro Offre.

    Le lien de suivi d'une Offre vue (HelloWork, WTTJ, Thales, TotalEnergies) est résolu par
    `liens` avant l'enregistrement, hors de toute transaction ; sans `liens`, par le réseau, avec
    le cache persistant. Un lien expiré ou indisponible laisse l'Offre sans URL : la clé floue la
    déduplique.
    """
    with Session(engine) as session:
        a_lire = list(session.scalars(_en_attente().order_by(MessageReleve.id)))
    if not a_lire:
        return []
    reels = liens_de_suivi_en_cache(engine, horloge) if liens is None else nullcontext(liens)
    with reels as resolution:
        return _lire_les_messages(
            engine, horloge, a_lire, mettre_en_file, lecteurs, fenetre, resolution
        )


def _lire_les_messages(
    engine: Engine,
    horloge: Horloge,
    a_lire: list[int],
    mettre_en_file: Callable[[list[int]], None],
    lecteurs: Mapping[str, Lecteur],
    fenetre: timedelta,
    liens: LiensDeSuivi,
) -> list[int]:
    en_file: list[int] = []
    for message_id in a_lire:
        try:
            a_evaluer = _lire_un_message(engine, horloge, message_id, lecteurs, fenetre, liens)
        except Exception as erreur:  # imprévue : ce message seul est en erreur, pas les suivants
            logger.exception("Lecture de l'alerte %s en échec", message_id)
            try:
                _noter_fin(engine, horloge, message_id, "en_erreur", erreur=erreur)
            except Exception:
                logger.exception("Alerte %s : l'erreur n'a pas pu être notée", message_id)
            continue
        if a_evaluer:
            mettre_en_file(a_evaluer)
            en_file += a_evaluer
    return en_file


def _lire_un_message(
    engine: Engine,
    horloge: Horloge,
    message_id: int,
    lecteurs: Mapping[str, Lecteur],
    fenetre: timedelta,
    liens: LiensDeSuivi,
) -> list[int]:
    """Lit un message : le lecteur puis la résolution des liens de suivi (réseau, chaque
    résolution gardée en cache aussitôt) tournent hors de toute transaction, puis une transaction
    courte enregistre ses Offres et son statut ensemble. Un plantage pendant la résolution ne
    laisse donc aucune Apparition, et la lecture suivante ne redemande que les liens non résolus."""
    with Session(engine) as session:
        message = session.get_one(MessageReleve, message_id)
        alerte = MessageAlerte(
            expediteur=message.expediteur,
            objet=message.objet,
            recu_le=en_utc(message.recu_le),
            corps=message.corps,
            corps_html=message.corps_html,
        )
    lecteur = lecteurs.get(alerte.expediteur.strip().lower())
    if lecteur is None:
        _noter_fin(engine, horloge, message_id, "sans_lecteur")
        return []
    try:
        lues = lecteur.lire(alerte)
        offres = [_resoudre_le_lien(offre, liens, message_id) for offre in lues.offres]
        lues = replace(lues, offres=offres)
    except Exception as erreur:
        logger.exception("Lecture de l'alerte %s (%s) en échec", message_id, lecteur.source)
        _noter_fin(engine, horloge, message_id, "en_erreur", lecteur.source, erreur)
        return []
    return _enregistrer_les_offres(
        engine, horloge, message_id, lecteur, alerte.recu_le, lues, fenetre
    )


class ResolutionEnEchec(RuntimeError):
    """Une erreur imprévue en résolvant un lien de suivi, réduite à son type et à l'hôte du lien."""


def _resoudre_le_lien(offre: OffreVue, liens: LiensDeSuivi, message_id: int) -> OffreVue:
    """L'Offre vue avec l'URL où mène son lien de suivi ; sans URL si le lien est expiré ou
    indisponible : elle est enregistrée quand même, et la clé floue la déduplique."""
    if offre.lien_de_suivi is None or offre.url is not None:
        return offre
    try:
        url = liens.resoudre(offre.lien_de_suivi)
    except LienIndisponible as erreur:
        logger.warning("Alerte %s : lien de suivi indisponible (%s)", message_id, erreur)
        url = None
    except Exception as erreur:
        # Le lien porte l'adresse du destinataire : ni `erreur_lecture` ni le journal ne doivent
        # le recevoir, même par le message ou la cause d'une erreur imprévue.
        raise ResolutionEnEchec(
            f"{type(erreur).__name__} en résolvant un lien de {hote_du_lien(offre.lien_de_suivi)}"
        ) from None
    return replace(offre, url=url)


def _noter_fin(
    engine: Engine,
    horloge: Horloge,
    message_id: int,
    statut: StatutMessage,
    source: str | None = None,
    erreur: Exception | None = None,
) -> None:
    with Session(engine) as session, session.begin():
        message = session.get_one(MessageReleve, message_id)
        if message.statut != "en_attente_de_lecture":
            return  # une autre lecture l'a déjà fini
        message.statut = statut
        if source is not None or message.echec_lecture_le is None:
            # Un échec déjà compté garde sa Source, même si son lecteur a été retiré.
            message.source_lecture = source
        message.lu_le = horloge.maintenant().astimezone(UTC)
        if erreur is not None:
            _noter_l_erreur(message, erreur)


def _noter_l_erreur(message: MessageReleve, erreur: Exception) -> None:
    message.statut = "en_erreur"
    message.erreur_lecture = f"{type(erreur).__name__} : {erreur}"
    if message.echec_lecture_le is None:  # seule la première erreur date l'échec
        message.echec_lecture_le = message.lu_le


def _enregistrer_les_offres(
    engine: Engine,
    horloge: Horloge,
    message_id: int,
    lecteur: Lecteur,
    vue_le: datetime,
    lues: CartesLues,
    fenetre: timedelta,
) -> list[int]:
    """Enregistre les Offres vues du message et le marque `lu`, en une transaction ; renvoie les
    Offres créées à mettre en file. Une erreur d'enregistrement met le message `en_erreur`."""
    source = lecteur.source
    maintenant = horloge.maintenant()
    ancienne = maintenant - vue_le > DELAI_ALERTE_RECENTE
    # Un email daté du futur n'est pas attendu plus tard que sa lecture.
    attendue_depuis = min(premiere_releve_apres(vue_le), maintenant).astimezone(UTC)
    with Session(engine) as session, session.begin():
        message = session.get_one(MessageReleve, message_id)
        if message.statut != "en_attente_de_lecture":
            return []  # une autre lecture l'a déjà fini
        message.source_lecture = source
        message.lu_le = horloge.maintenant().astimezone(UTC)
        creees: list[int] = []
        a_evaluer: list[int] = []
        try:
            with session.begin_nested():  # une erreur n'annule que les Offres de ce message
                for offre in lues.offres:
                    resultat = _enregistrer_offre_vue(
                        session, offre, source, vue_le, fenetre, lecteur.champs_requis
                    )
                    resultat.apparition.message_releve_id = message.id
                    if resultat.creee:
                        creees.append(resultat.offre.id)
                        resultat.offre.ecartee_du_pre_tri = _motif_d_ecart(offre, ancienne)
                    elif resultat.offre.ecartee_du_pre_tri == ALERTE_ANCIENNE and not ancienne:
                        # Écartée pour son seul âge, elle est revue dans un email récent : elle
                        # part en Adéquation comme une Offre nouvelle.
                        resultat.offre.ecartee_du_pre_tri = None
                    else:
                        continue
                    if resultat.offre.ecartee_du_pre_tri:
                        # Elle n'ira jamais au Tri : elle n'est pas non plus tirée pour l'aveugle.
                        continue
                    resultat.offre.attendue_depuis = attendue_depuis
                    # Le tirage précède la mise en file : aucune notification ne part avant
                    # qu'il ait caché l'Adéquation d'une Offre tirée.
                    tirer_pour_l_aveugle(session, resultat.offre.id, source, horloge)
                    a_evaluer.append(resultat.offre.id)
        except Exception as erreur:
            logger.exception("Enregistrement de l'alerte %s (%s) en échec", message_id, source)
            _noter_l_erreur(message, erreur)
            return []
        message.statut = "lu"
        message.offres_vues = len(lues.offres)
        message.cartes_ignorees = lues.ignorees
        message.offres_nouvelles = len(creees)
        return a_evaluer


def _motif_d_ecart(offre: OffreVue, ancienne: bool) -> str | None:
    """Pourquoi une Offre nouvelle n'ira pas au Pré-tri, ou `None` si elle y va."""
    if lieu_hors_france(offre.lieu):
        return "hors France"
    if ancienne:
        return ALERTE_ANCIENNE
    return None


def _enregistrer_offre_vue(
    session: Session,
    offre: OffreVue,
    source: str,
    vue_le: datetime,
    fenetre: timedelta,
    champs_requis: tuple[str, ...],
) -> Result:
    return enregistrer_offre(
        session,
        vue_le=vue_le,
        source=source,
        entreprise=offre.entreprise,
        titre=offre.titre,
        ville=extraire_ville(offre.lieu) or "",
        url=offre.url,
        texte=offre.texte,
        texte_partiel=offre.texte_partiel,
        collectes=offre.collectes,
        fenetre=fenetre,
        champs_requis=champs_requis,
        mentions=offre.mentions,
        publiee_le=offre.publiee_le,
        salaire_affiche=offre.salaire_affiche,
    )


def remettre_en_lecture(engine: Engine, *, lecteurs: Mapping[str, Lecteur] = LECTEURS) -> int:
    """Remet en attente de lecture, après la correction ou l'ajout d'un lecteur, les emails
    d'alerte en erreur et ceux restés sans lecteur dont l'expéditeur en a désormais un ; renvoie
    leur nombre. La lecture suivante les lit à nouveau : comme un message en erreur ou sans
    lecteur n'a laissé aucune Apparition, aucune n'est doublée."""
    with Session(engine) as session, session.begin():
        candidats = session.scalars(
            select(MessageReleve).where(
                MessageReleve.dossier == ALERTES,
                MessageReleve.statut.in_(("en_erreur", "sans_lecteur")),
            )
        )
        remis = [
            m
            for m in candidats
            if m.statut == "en_erreur" or m.expediteur.strip().lower() in lecteurs
        ]
        for message in remis:
            message.statut = "en_attente_de_lecture"
            message.erreur_lecture = None
        return len(remis)
