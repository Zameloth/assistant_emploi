"""API de création manuelle d'une Offre (URL ou texte collé)."""

from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, model_validator
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import InformationsManquantes, enregistrer_offre
from assistant_emploi.config import Settings

router = APIRouter()


@lru_cache
def _engine() -> Engine:
    return create_engine(Settings().database_url)


def get_session() -> Iterator[Session]:
    with Session(_engine()) as session:
        yield session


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
    corps: OffreManuelle,
    reponse: Response,
    session: Annotated[Session, Depends(get_session)],
) -> OffreEnregistree:
    """Crée une Offre à la main ; si elle est déjà connue, ajoute une Apparition (200)."""
    try:
        resultat = enregistrer_offre(
            session,
            entreprise=corps.entreprise,
            titre=corps.titre,
            ville=corps.ville,
            url=corps.url,
            texte=corps.texte,
        )
    except InformationsManquantes as erreur:
        raise HTTPException(status_code=422, detail=str(erreur)) from erreur
    session.commit()
    if not resultat.creee:
        reponse.status_code = 200
    return OffreEnregistree(
        offre_id=resultat.offre.id, apparition_id=resultat.apparition.id, creee=resultat.creee
    )
