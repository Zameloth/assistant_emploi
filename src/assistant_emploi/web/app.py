from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from procrastinate import App

from assistant_emploi.web.travaux import routeur_travaux
from assistant_emploi.worker.app import construire_app_depuis_l_environnement


def create_app(file: App | None = None) -> FastAPI:
    """`file` : l'application procrastinate où web met les travaux ; par défaut, celle de
    l'environnement (connexion ouverte au démarrage seulement)."""
    file_fournie = file is not None
    if file is None:
        file = construire_app_depuis_l_environnement()
    file_de_travaux = file

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if file_fournie:
            yield
        else:
            async with file_de_travaux.open_async():
                yield

    app = FastAPI(title="Assistant emploi", lifespan=lifespan)
    app.include_router(routeur_travaux(file_de_travaux))

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
