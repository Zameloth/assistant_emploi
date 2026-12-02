from fastapi import FastAPI

from assistant_emploi.collecte.api import router as collecte_router


def create_app() -> FastAPI:
    app = FastAPI(title="Assistant emploi")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(collecte_router)

    return app
