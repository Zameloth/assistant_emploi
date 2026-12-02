"""API de création manuelle d'une Offre (URL ou texte collé)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, model_validator
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import InformationsManquantes, enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.db import get_session

router = APIRouter()


def get_settings(request: Request) -> Settings:
    """Les réglages injectés dans `create_app` (une seule source de config)."""
    return request.app.state.settings


class OffreManuelle(BaseModel):
    url: str | None = None
    texte: str | None = None
    entreprise: str = ""
    titre: str = ""
    ville: str = ""

    @model_validator(mode="after")
    def _url_ou_texte(self) -> "OffreManuelle":
        if not (self.url or self.texte):
            raise ValueError("une URL ou un texte collé est requis")
        return self


class OffreEnregistree(BaseModel):
    offre_id: int
    apparition_id: int
    creee: bool


@router.post("/offres", response_model=OffreEnregistree, status_code=201)
def creer_offre(
    body: OffreManuelle,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> OffreEnregistree:
    """Crée une Offre à la main ; si elle est déjà connue, ajoute une Apparition (200)."""
    try:
        result = enregistrer_offre(
            session,
            entreprise=body.entreprise,
            titre=body.titre,
            ville=body.ville,
            url=body.url,
            texte=body.texte,
            vue_le=datetime.now(UTC),
            fenetre=timedelta(days=settings.fenetre_deduplication_jours),
        )
    except InformationsManquantes as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    if not result.creee:
        response.status_code = 200
    return OffreEnregistree(
        offre_id=result.offre.id, apparition_id=result.apparition.id, creee=result.creee
    )
