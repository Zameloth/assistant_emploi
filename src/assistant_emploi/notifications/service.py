import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from assistant_emploi.notifications.models import AbonnementPush
from assistant_emploi.notifications.port import (
    AbonnementExpire,
    Destinataire,
    Notification,
    Push,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultatEnvoi:
    envoyees: int
    purgees: int
    echecs: int = 0
    """Appareils qui n'ont pas répondu (réseau, refus, 5xx) : leur abonnement est gardé."""


def abonner(
    session: Session, destinataire: Destinataire, *, libelle: str, maintenant: datetime
) -> AbonnementPush:
    """Un abonnement par appareil : ré-abonner un endpoint connu met à jour ses clés."""
    abonnement = session.scalar(
        select(AbonnementPush).where(AbonnementPush.endpoint == destinataire.endpoint)
    )
    if abonnement is None:
        abonnement = AbonnementPush(endpoint=destinataire.endpoint, cree_le=maintenant)
    abonnement.p256dh, abonnement.auth = destinataire.p256dh, destinataire.auth
    abonnement.libelle = libelle
    session.add(abonnement)
    session.flush()
    return abonnement


def envoyer_a_tous(
    session: Session, push: Push, notification: Notification, *, maintenant: datetime
) -> ResultatEnvoi:
    """Envoie à chaque appareil abonné ; la panne d'un appareil n'arrête pas les autres. L'appelant
    commite : purges et `dernier_succes_le` sont écrits dans la session."""
    envoyees = purgees = echecs = 0
    for abonnement in session.scalars(select(AbonnementPush).order_by(AbonnementPush.id)):
        destinataire = Destinataire(abonnement.endpoint, abonnement.p256dh, abonnement.auth)
        try:
            push.envoyer(destinataire, notification)
        except AbonnementExpire:
            session.delete(abonnement)
            purgees += 1
        except Exception as erreur:
            # Ni l'endpoint ni le message d'erreur : l'endpoint est une URL secrète de l'appareil.
            logger.warning(
                "Push vers l'abonnement %s en échec : %s", abonnement.id, type(erreur).__name__
            )
            echecs += 1
        else:
            abonnement.dernier_succes_le = maintenant
            envoyees += 1
    return ResultatEnvoi(envoyees=envoyees, purgees=purgees, echecs=echecs)


def desabonner(session: Session, endpoint: str) -> None:
    session.execute(delete(AbonnementPush).where(AbonnementPush.endpoint == endpoint))
