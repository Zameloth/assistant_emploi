"""Le navigateur supervisé vu de la SPA (#65) : où ouvrir Neko dans l'écran partagé du
formulaire, sur PC, à quelle extension parler dans son panneau (#125), et où ranger les pages
qu'elle enregistre (#126)."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from assistant_emploi.horloge import Horloge
from assistant_emploi.navigateur.instantane import DossierPublic, ranger_les_cadres
from assistant_emploi.navigateur.port import CadreEnregistre
from assistant_emploi.web.candidatures import get_horloge

logger = logging.getLogger(__name__)

router = APIRouter()


class NavigateurSupervise(BaseModel):
    url: str | None
    """L'interface de Neko (`NEKO_URL`), à ouvrir dans une iframe ; absente sans Neko."""
    origines_extension: list[str]
    """Les origines de l'extension (`ORIGINES_EXTENSION`) : la SPA, dans le panneau latéral, ne
    parle qu'à elles."""


@router.get("/navigateur")
async def navigateur_supervise(request: Request) -> NavigateurSupervise:
    etat = request.app.state
    return NavigateurSupervise(url=etat.neko_url, origines_extension=etat.origines_extension)


class PageAEnregistrer(BaseModel):
    cadres: list[CadreEnregistre] = Field(min_length=1)
    """Le DOM de chaque cadre lu par l'extension, le principal d'abord."""


class PageEnregistree(BaseModel):
    instantane: str
    """Le nom du dossier de l'instantané, dans le volume privé `instantanes`."""


@router.post("/navigateur/instantanes", status_code=201)
def enregistrer_cette_page(
    body: PageAEnregistrer, request: Request, horloge: Annotated[Horloge, Depends(get_horloge)]
) -> PageEnregistree:
    """« Enregistrer cette page » depuis l'extension (#126) : range les cadres dans le dossier privé
    des instantanés, comme la commande du `pilote` (#95)."""
    vers = request.app.state.settings.instantanes_dir
    try:
        dossier = ranger_les_cadres(body.cadres, vers, moment=horloge.maintenant())
    except DossierPublic as refus:
        raise HTTPException(503, str(refus)) from refus
    except OSError as erreur:
        logger.exception("instantané non enregistré dans %s", vers)
        raise HTTPException(503, "Le dossier des instantanés est inaccessible.") from erreur
    return PageEnregistree(instantane=dossier.name)
