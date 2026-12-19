"""Le navigateur supervisé vu de la SPA (#65) : où ouvrir Neko dans l'écran partagé du
formulaire, sur PC."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter()


class NavigateurSupervise(BaseModel):
    url: str | None
    """L'interface de Neko (`NEKO_URL`), à ouvrir dans une iframe ; absente sans Neko."""


@router.get("/navigateur")
async def navigateur_supervise(request: Request) -> NavigateurSupervise:
    return NavigateurSupervise(url=request.app.state.neko_url)
