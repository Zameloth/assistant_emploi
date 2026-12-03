"""Service de la SPA React (ADR 0002) : le build de `frontend/` servi sur la même origine que l'API.

Pas de montage `/` : un montage attrape tout, y compris les routes ajoutées après lui. La SPA
n'intervient qu'en dernier recours, sur un 404 (aucune route d'API n'a répondu) : elle sert alors le
fichier statique demandé, ou `index.html` pour une navigation du navigateur (GET/HEAD qui accepte
`text/html`). Un appel d'API (`Accept: application/json` ou `*/*`) vers un chemin inconnu garde
donc son 404 JSON.
"""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

CACHE_COQUILLE = "no-cache"
CACHE_ASSETS = "public, max-age=31536000, immutable"


def _est_navigation(scope: Scope) -> bool:
    if scope["method"] not in ("GET", "HEAD"):
        return False
    for nom, valeur in scope["headers"]:
        if nom == b"accept":
            return b"text/html" in valeur
    return False


class FichiersSpa(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            reponse = await super().get_response(path, scope)
        except HTTPException as erreur:
            # Un chemin avec extension est un fichier manquant (ex. un asset), pas une route SPA.
            if erreur.status_code != 404 or "." in Path(path).name or not _est_navigation(scope):
                raise
            reponse = await super().get_response("index.html", scope)
        if path.startswith("assets/"):
            reponse.headers["Cache-Control"] = CACHE_ASSETS
        elif reponse.headers.get("content-type", "").startswith("text/html"):
            reponse.headers["Cache-Control"] = CACHE_COQUILLE
        return reponse


def installer_spa(app: FastAPI, dist: Path) -> None:
    """Sans build (`index.html` absent : dev de l'API seule, tests), l'app ne sert pas la SPA."""
    if not (dist / "index.html").is_file():
        return
    fichiers = FichiersSpa(directory=dist, html=True)

    @app.exception_handler(404)
    async def repli(request: Request, erreur: Exception) -> Response:
        if request.method in ("GET", "HEAD") and isinstance(erreur, HTTPException):
            try:
                return await fichiers.get_response(request.url.path.lstrip("/"), request.scope)
            except HTTPException:
                pass
        return await http_exception_handler(request, erreur)  # type: ignore[arg-type]
