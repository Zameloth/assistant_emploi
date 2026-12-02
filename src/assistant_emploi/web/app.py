from fastapi import FastAPI

from assistant_emploi.web.offres import router as offres_router


def create_app() -> FastAPI:
    app = FastAPI(title="Assistant emploi")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(offres_router)

    return app
