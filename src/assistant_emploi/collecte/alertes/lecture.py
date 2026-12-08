"""La lecture des alertes : chaque email d'alerte relevé devient des Offres et des Apparitions.

Usage, depuis le travail `collecte.lecture_alertes` (mis en file à la fin de chaque Relève qui a
stocké des emails d'alerte) :

    lire_alertes(engine, horloge, mettre_en_file=en_file)
    # `en_file` reçoit, message par message, les Offres créées à évaluer, sitôt commitées

Seuls les messages de `Folders/Alertes` en attente de lecture sont lus. Le lecteur est choisi par
l'expéditeur exact (`LECTEURS`) ; chaque message est lu dans sa propre transaction, qui enregistre
ses Offres et son statut de fin de lecture ensemble : un message en erreur n'a laissé aucune
Apparition, et sa relecture n'en double aucune.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.alertes.lecteur import LireAlerte, MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.linkedin import lire_linkedin
from assistant_emploi.collecte.ats.texte import extraire_ville, lieu_hors_france
from assistant_emploi.collecte.dedup import FENETRE_PAR_DEFAUT
from assistant_emploi.collecte.service import Result, en_utc, enregistrer_offre
from assistant_emploi.evaluation.alerte_aveugle import tirer_pour_l_aveugle
from assistant_emploi.horloge import Horloge
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.messagerie.port import ALERTES

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Lecteur:
    source: str
    """La Source des Apparitions que crée le lecteur (`linkedin`, `indeed`…)."""
    lire: LireAlerte


LECTEURS: Final[Mapping[str, Lecteur]] = {
    "jobalerts-noreply@linkedin.com": Lecteur("linkedin", lire_linkedin),
}
"""Le lecteur de chaque expéditeur d'alertes, par adresse exacte (en minuscules). Un expéditeur
absent, inconnu ou connu sans intérêt (les recommandations Indeed de `no-reply@indeed.com` et
`donotreply@match.indeed.com`, sans ID stable), laisse son message `sans_lecteur`."""


class AucuneOffre(ValueError):
    """Le lecteur n'a trouvé aucune Offre dans l'email : son gabarit a sans doute changé."""


def lire_alertes(
    engine: Engine,
    horloge: Horloge,
    *,
    mettre_en_file: Callable[[list[int]], None] = lambda _: None,
    lecteurs: Mapping[str, Lecteur] = LECTEURS,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
) -> list[int]:
    """Lit chaque email d'alerte en attente de lecture et renvoie les Offres mises en file.

    Chaque Offre vue passe par `enregistrer_offre` (Source du lecteur, vue à la date du message).
    Une Offre nouvelle dont le lieu est clairement hors de France est enregistrée avec son motif
    (`ecartee_du_pre_tri`) sans être mise en file ; les autres partent en Adéquation, par
    `mettre_en_file`, après le commit de leur message.

    Fin de lecture du message : `lu` (avec ses Offres vues et nouvelles), `sans_lecteur`, ou
    `en_erreur` si le lecteur lève ou ne trouve aucune Offre ; l'erreur d'un message n'arrête pas
    la lecture des suivants.
    """
    with Session(engine) as session:
        a_lire = list(
            session.scalars(
                select(MessageReleve.id)
                .where(
                    MessageReleve.dossier == ALERTES,
                    MessageReleve.statut == "en_attente_de_lecture",
                )
                .order_by(MessageReleve.id)
            )
        )
    en_file: list[int] = []
    for message_id in a_lire:
        a_evaluer = _lire_un_message(engine, horloge, message_id, lecteurs, fenetre)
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
) -> list[int]:
    with Session(engine) as session, session.begin():
        message = session.get_one(MessageReleve, message_id)
        message.lu_le = horloge.maintenant().astimezone(UTC)
        lecteur = lecteurs.get(message.expediteur.strip().lower())
        if lecteur is None:
            message.statut = "sans_lecteur"
            return []
        message.source_lecture = lecteur.source
        vue_le = en_utc(message.recu_le)
        alerte = MessageAlerte(
            expediteur=message.expediteur,
            objet=message.objet,
            recu_le=vue_le,
            corps=message.corps,
            corps_html=message.corps_html,
        )
        creees: list[int] = []
        a_evaluer: list[int] = []
        try:
            with session.begin_nested():  # une erreur n'annule que les Offres de ce message
                offres = lecteur.lire(alerte)
                if not offres:
                    raise AucuneOffre("le lecteur n'a trouvé aucune Offre (gabarit changé ?)")
                for offre in offres:
                    resultat = _enregistrer(session, offre, lecteur.source, vue_le, fenetre)
                    if resultat.creee:
                        creees.append(resultat.offre.id)
                        if lieu_hors_france(offre.lieu):
                            resultat.offre.ecartee_du_pre_tri = "hors France"
                        else:
                            # Le tirage précède la mise en file : aucune notification ne part
                            # avant qu'il ait caché l'Adéquation d'une Offre tirée.
                            tirer_pour_l_aveugle(
                                session, resultat.offre.id, lecteur.source, horloge
                            )
                            a_evaluer.append(resultat.offre.id)
        except Exception as erreur:
            logger.exception("Lecture de l'alerte %s (%s) en échec", message_id, lecteur.source)
            message.statut = "en_erreur"
            message.erreur_lecture = f"{type(erreur).__name__} : {erreur}"
            return []
        message.statut = "lu"
        message.offres_vues = len(offres)
        message.offres_nouvelles = len(creees)
        return a_evaluer


def _enregistrer(
    session: Session, offre: OffreVue, source: str, vue_le: datetime, fenetre: timedelta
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
        collectes=offre.collectes,
        fenetre=fenetre,
        mentions=offre.mentions,
    )


def remettre_en_lecture(engine: Engine) -> int:
    """Remet en attente de lecture les emails d'alerte en erreur, après la correction de leur
    lecteur ; renvoie leur nombre. La lecture suivante les relit : comme un message en erreur
    n'a laissé aucune Apparition, la relecture n'en double aucune."""
    with Session(engine) as session, session.begin():
        en_erreur = list(
            session.scalars(
                select(MessageReleve).where(
                    MessageReleve.dossier == ALERTES, MessageReleve.statut == "en_erreur"
                )
            )
        )
        for message in en_erreur:
            message.statut = "en_attente_de_lecture"
            message.erreur_lecture = None
        return len(en_erreur)
