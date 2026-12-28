"""Le navigateur supervisé vu de la SPA (#65) : où ouvrir Neko dans l'écran partagé du
formulaire, sur PC, et à quelle extension parler dans son panneau (#125)."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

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
