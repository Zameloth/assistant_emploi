"""Service de la SPA React (ADR 0002) : le build de `frontend/` servi sur la même origine que l'API.

L'API applicative vit sous `/api`, et tout le reste revient à la SPA. Pas de montage `/` : un
montage attrape tout, y compris les routes ajoutées après lui. La SPA n'intervient qu'en dernier
recours, quand aucune route n'a répondu (404, ou 405 d'une route de même chemin) : tout GET/HEAD
hors `/api` et hors routes techniques de la racine reçoit le fichier statique demandé, ou
`index.html`. Un chemin `/api/*` inconnu garde son 404 JSON, et un fichier manquant (chemin avec
extension) reste un 404.
"""

import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from assistant_emploi.web.securite import CHEMINS_EXEMPTES

logger = logging.getLogger(__name__)

PREFIXE_API = "/api"
CACHE_COQUILLE = "no-cache"  # aussi pour `sw.js`, que le navigateur doit revalider
CACHE_ASSETS = "public, max-age=31536000, immutable"


class FichiersSpa(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            reponse = await super().get_response(path, scope)
        except HTTPException as erreur:
            # Un chemin avec extension est un fichier manquant (ex. un asset), pas une route SPA.
            if erreur.status_code != 404 or "." in Path(path).name:
                raise
            reponse = await super().get_response("index.html", scope)
        if path.startswith("assets/"):
            reponse.headers["Cache-Control"] = CACHE_ASSETS
        elif path == "sw.js" or reponse.headers.get("content-type", "").startswith("text/html"):
            reponse.headers["Cache-Control"] = CACHE_COQUILLE
        return reponse


def _revient_a_la_spa(request: Request) -> bool:
    chemin = request.url.path
    return (
        request.method in ("GET", "HEAD")
        and chemin != PREFIXE_API
        and not chemin.startswith(PREFIXE_API + "/")
        and chemin not in CHEMINS_EXEMPTES
    )


def installer_spa(app: FastAPI, dist: Path) -> None:
    """Sans build (`index.html` absent : dev de l'API seule, tests), l'app ne sert pas la SPA."""
    if not (dist / "index.html").is_file():
        logger.warning("SPA absente (%s/index.html introuvable) : seule l'API est servie", dist)
        return
    fichiers = FichiersSpa(directory=dist, html=True)

    async def repli(request: Request, erreur: Exception) -> Response:
        if _revient_a_la_spa(request):
            try:
                return await fichiers.get_response(request.url.path.lstrip("/"), request.scope)
            except HTTPException:
                pass
        return await http_exception_handler(request, erreur)  # type: ignore[arg-type]

    app.add_exception_handler(404, repli)
    app.add_exception_handler(405, repli)
