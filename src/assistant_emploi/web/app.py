from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="Assistant emploi")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
