"""La présentation d'une Offre à l'utilisateur : la première fois qu'un Digest ou une Alerte
immédiate la lui annonce. Une Offre présentée ne revient plus dans un Digest."""

from collections.abc import Iterable
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.notifications.models import PresentationOffre


def offres_presentees(session: Session) -> set[int]:
    return set(session.scalars(select(PresentationOffre.offre_id)))


def presenter(
    session: Session,
    offre_ids: Iterable[int],
    *,
    par: Literal["digest", "alerte"],
    maintenant: datetime,
) -> None:
    """Note la présentation de ces Offres ; une Offre déjà présentée garde la première. L'appelant
    commite."""
    deja = offres_presentees(session)
    for offre_id in offre_ids:
        if offre_id not in deja:
            session.add(PresentationOffre(offre_id=offre_id, presentee_le=maintenant, par=par))
