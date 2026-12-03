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


@dataclass(frozen=True)
class ResultatEnvoi:
    envoyees: int
    purgees: int


def abonner(
    session: Session,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    libelle: str,
    maintenant: datetime,
) -> AbonnementPush:
    """Un abonnement par appareil : ré-abonner un endpoint connu met à jour ses clés."""
    abonnement = session.scalar(select(AbonnementPush).where(AbonnementPush.endpoint == endpoint))
    if abonnement is None:
        abonnement = AbonnementPush(endpoint=endpoint, cree_le=maintenant)
    abonnement.p256dh, abonnement.auth, abonnement.libelle = p256dh, auth, libelle
    session.add(abonnement)
    session.flush()
    return abonnement


def envoyer_a_tous(
    session: Session, push: Push, notification: Notification, *, maintenant: datetime
) -> ResultatEnvoi:
    envoyees = purgees = 0
    for abonnement in session.scalars(select(AbonnementPush).order_by(AbonnementPush.id)):
        destinataire = Destinataire(abonnement.endpoint, abonnement.p256dh, abonnement.auth)
        try:
            push.envoyer(destinataire, notification)
        except AbonnementExpire:
            session.delete(abonnement)
            purgees += 1
        else:
            abonnement.dernier_succes_le = maintenant
            envoyees += 1
    return ResultatEnvoi(envoyees=envoyees, purgees=purgees)


def desabonner(session: Session, endpoint: str) -> None:
    session.execute(delete(AbonnementPush).where(AbonnementPush.endpoint == endpoint))
