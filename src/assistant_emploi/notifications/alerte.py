"""L'Alerte immédiate : la notification d'une Offre dont l'Adéquation dépasse le seuil élevé.

Usage, par le travail `alerte_immediate` du worker, une fois l'Adéquation complète enregistrée :

    envoyer_alerte_immediate(session, push, offre_id, horloge=horloge)

Titre : score · intitulé · entreprise. Corps : le lieu, le contrat et la première justification.
Un tap ouvre `/offres/:id`. Le pipeline d'Adéquation décide du seuil (`alerte_immediate`) ; ici,
on n'envoie que si l'Adéquation terminée le marque, et une seule fois (`alerte_envoyee_le`).

Une Offre d'alerte tirée pour l'aveugle (#87) n'a jamais d'Alerte immédiate, car taire ou envoyer
l'alerte trahirait son score. À la place, à la fin de son Adéquation, une notification neutre
part pour chacune, quel que soit son score : « Une Offre à labelliser », avec l'intitulé et
l'entreprise, et un tap vers `/tri`. Elle suit les mêmes règles d'envoi (une seule fois, notée
envoyée seulement si un appareil l'a reçue, Offre alors présentée).

Une Offre de tirage à l'aveugle (#103), déjà évaluée avant que l'utilisateur ouvre le Tri, n'en a
aucune, ni neutre ni Alerte immédiate, même une fois dévoilée.
"""

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, derniere_adequation
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.vocabulaire import libelle_contrat
from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle, est_une_offre_d_alerte
from assistant_emploi.evaluation.tirage import est_un_tirage
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.libelles import corps_alerte_aveugle, intitule_offre
from assistant_emploi.notifications.models import PresentationOffre
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.presentation import presenter
from assistant_emploi.notifications.service import ResultatEnvoi, envoyer_a_tous
from assistant_emploi.suivi.models import CandidatureEnCache, OffreTriee


def envoyer_alerte_immediate(
    session: Session, push: Push, offre_id: int, *, horloge: Horloge
) -> ResultatEnvoi | None:
    """Envoie l'Alerte de l'Offre (ou, pour une Offre d'alerte à l'aveugle, la notification neutre ;
    jamais d'Alerte pour une Offre d'alerte, même dévoilée) ;
    `None` pour une Offre de tirage à l'aveugle (#103, jamais de notification), si son Adéquation
    terminée n'est pas marquée, si l'utilisateur connaît déjà l'Offre (présentée, décidée ou
    en Candidature : une fusion (#153) le donne à une Offre pas encore évaluée), ou si l'envoi est
    déjà parti. L'envoi n'est noté (et l'Offre présentée) que si un appareil l'a reçu :
    l'appelant s'en sert pour réessayer, et commite. Fuite de timing acceptée : une Offre d'alerte
    éliminée au Pré-tri est notifiée plus tôt (voir `evaluation.alerte_aveugle`)."""
    if est_un_tirage(session, offre_id):
        return None  # L'utilisateur ne l'a pas vue arriver : aucune notification, même dévoilée
    adequation = derniere_adequation(session, offre_id)
    if adequation is None or not adequation.terminee:
        return None
    a_l_aveugle = est_a_l_aveugle(session, offre_id)
    # Une Offre d'alerte dévoilée n'a plus d'Alerte : l'utilisateur vient de voir son score.
    if not a_l_aveugle and (
        not adequation.alerte_immediate or est_une_offre_d_alerte(session, offre_id)
    ):
        return None
    if adequation.alerte_envoyee_le is not None:
        return None
    if not a_l_aveugle and _connue_de_l_utilisateur(session, offre_id):
        return None
    # Le verrou de la ligne : deux workers ne l'envoient pas deux fois ; le second relit ensuite.
    ligne = session.get_one(Adequation, adequation.id, with_for_update=True, populate_existing=True)
    if ligne.alerte_envoyee_le is not None:
        return None
    offre = session.get_one(OffreCanonique, offre_id)
    notification = (
        Notification(
            titre="Une Offre à labelliser",
            corps=corps_alerte_aveugle(offre.titre, offre.entreprise),
            url="/tri",
            urgence="high",
        )
        if a_l_aveugle
        else Notification(
            titre=intitule_offre(adequation.score, offre.titre, offre.entreprise),
            corps=_corps(offre, adequation),
            url=f"/offres/{offre_id}",
            urgence="high",
        )
    )
    resultat = envoyer_a_tous(session, push, notification, maintenant=horloge.maintenant())
    if resultat.envoyees:
        ligne.alerte_envoyee_le = horloge.maintenant()
        presenter(session, [offre_id], par="alerte", maintenant=horloge.maintenant())
    return resultat


def _connue_de_l_utilisateur(session: Session, offre_id: int) -> bool:
    return (
        session.get(PresentationOffre, offre_id) is not None
        or session.get(OffreTriee, offre_id) is not None
        or session.scalar(select(exists().where(CandidatureEnCache.offre_id == offre_id))) is True
    )


def _corps(offre: OffreCanonique, adequation: AdequationLue) -> str:
    """Le lieu, le contrat et la première justification (absente si l'Adéquation n'a aucun
    critère)."""
    morceaux = [offre.ville, libelle_contrat(adequation.champs.avec_connus(offre.champs).contrat)]
    if adequation.complete and adequation.complete.criteres:
        morceaux.append(adequation.complete.criteres[0].justification)
    return " · ".join(morceaux)
