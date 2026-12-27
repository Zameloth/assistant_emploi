"""`/metrics`, lu par le Prometheus de self-host : hors de `/api`, sans authentification (ADR 0003).

Une base injoignable donne une 500 : la cible tombe et l'alerte générique de self-host part.
Un service Dépôt injoignable, lui, n'est qu'une métrique : le reste est servi.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.port import Depot
from assistant_emploi.exploitation.metriques import exposition
from assistant_emploi.horloge import Horloge
from assistant_emploi.web.candidatures import get_depot, get_horloge

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def metrics(
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> Response:
    # `headers` et non `media_type` : Starlette ajouterait un second `charset`.
    return Response(
        exposition(session, horloge, depot), headers={"content-type": CONTENT_TYPE_LATEST}
    )
