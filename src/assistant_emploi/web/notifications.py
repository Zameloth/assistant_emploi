"""API Web Push : clé publique VAPID, abonnement d'un appareil, notification de test."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.endpoint import endpoint_autorise, hotes_depuis
from assistant_emploi.notifications.port import Destinataire, Notification, Push
from assistant_emploi.notifications.service import (
    ResultatEnvoi,
    abonner,
    desabonner,
    envoyer_a_tous,
)
from assistant_emploi.web.candidatures import get_horloge
from assistant_emploi.web.offres import get_settings

router = APIRouter(prefix="/push")


class ClePublique(BaseModel):
    cle: str


@router.get("/cle-publique", response_model=ClePublique)
def cle_publique(settings: Annotated[Settings, Depends(get_settings)]) -> ClePublique:
    if settings.vapid_public_key is None:
        raise HTTPException(503, "Web Push non configuré (VAPID_PUBLIC_KEY)")
    return ClePublique(cle=settings.vapid_public_key)


def get_push(request: Request) -> Push:
    push = request.app.state.push
    if push is None:
        raise HTTPException(503, "Web Push non configuré (VAPID_PRIVATE_KEY, VAPID_SUJET)")
    return push


class Cles(BaseModel):
    p256dh: str
    auth: str


class DemandeAbonnement(BaseModel):
    """La forme de `PushSubscription.toJSON()`, plus le libellé de l'appareil."""

    endpoint: str
    keys: Cles
    libelle: str = ""


@router.post("/abonnements", status_code=201)
def abonnement(
    body: DemandeAbonnement,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    settings: Annotated[Settings, Depends(get_settings)],
    _: Annotated[Push, Depends(get_push)],
) -> None:
    if not endpoint_autorise(body.endpoint, hotes_depuis(settings.push_hotes_autorises)):
        raise HTTPException(422, "Endpoint refusé : ce n'est pas un service de push connu")
    abonner(
        session,
        Destinataire(body.endpoint, body.keys.p256dh, body.keys.auth),
        libelle=body.libelle,
        maintenant=horloge.maintenant(),
    )
    session.commit()


class DemandeDesabonnement(BaseModel):
    endpoint: str


@router.delete("/abonnements", status_code=204)
def desabonnement(
    body: DemandeDesabonnement, session: Annotated[Session, Depends(get_session)]
) -> Response:
    desabonner(session, body.endpoint)
    session.commit()
    return Response(status_code=204)


# Une route profonde à paramètre (et non l'onglet d'ouverture) : la vérification sur l'appareil
# prouve ainsi que le clic ouvre bien la route de la notification.
NOTIFICATION_DE_TEST = Notification(
    titre="Notification de test",
    corps="Le canal de notification fonctionne.",
    url="/a-confirmer/1",
)


@router.post("/test", response_model=ResultatEnvoi)
def notification_de_test(
    session: Annotated[Session, Depends(get_session)],
    push: Annotated[Push, Depends(get_push)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> ResultatEnvoi:
    resultat = envoyer_a_tous(session, push, NOTIFICATION_DE_TEST, maintenant=horloge.maintenant())
    session.commit()
    return resultat
