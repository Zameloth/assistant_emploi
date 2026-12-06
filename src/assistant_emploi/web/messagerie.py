"""API des emails relevés que la détection des transitions a lus sans en tirer de suggestion."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.messagerie.detection import lister_sans_suite

router = APIRouter()


class MessageSansSuiteAffiche(BaseModel):
    id: int
    objet: str
    expediteur: str
    recu_le: datetime
    dossier: str | None
    """La Candidature à laquelle il est rattaché ; absent s'il ne l'est à aucune."""
    entreprise: str | None


@router.get("/messages/sans-suite")
def lister(session: Annotated[Session, Depends(get_session)]) -> list[MessageSansSuiteAffiche]:
    """Les emails reçus lus sans suggestion : non rattachés, rattachés à une Candidature close,
    sans rien à confirmer, ou restés illisibles. Visibles, jamais une suggestion inventée."""
    return [
        MessageSansSuiteAffiche(
            id=m.id,
            objet=m.objet,
            expediteur=m.expediteur,
            recu_le=m.recu_le,
            dossier=m.dossier,
            entreprise=m.entreprise,
        )
        for m in lister_sans_suite(session)
    ]
