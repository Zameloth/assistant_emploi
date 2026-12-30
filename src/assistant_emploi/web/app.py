from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from procrastinate import App

from assistant_emploi.collecte.ats import ClientRegule, TransportHttpx
from assistant_emploi.collecte.ats.enrichissement import RegistreAts
from assistant_emploi.collecte.extraction import Extracteur
from assistant_emploi.collecte.page import Pages, PagesHttpx
from assistant_emploi.collecte.saisie import Extraction
from assistant_emploi.collecte.sites_carriere import client_poli, registre_par_lien
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm.notation_langfuse import NotationLangfuse
from assistant_emploi.llm.ports import Notation
from assistant_emploi.llm.traces import traces_du_processus
from assistant_emploi.notifications.port import Push
from assistant_emploi.notifications.reglages import depuis_reglages
from assistant_emploi.travaux import job_queue_depuis_url
from assistant_emploi.web import travaux
from assistant_emploi.web.candidatures import router as candidatures_router
from assistant_emploi.web.comparaisons import router as comparaisons_router
from assistant_emploi.web.envoi import router as envoi_router
from assistant_emploi.web.formulaire import router as formulaire_router
from assistant_emploi.web.fusion import router as fusion_router
from assistant_emploi.web.labels import router as labels_router
from assistant_emploi.web.messagerie import router as messagerie_router
from assistant_emploi.web.metriques import router as metriques_router
from assistant_emploi.web.navigateur import router as navigateur_router
from assistant_emploi.web.notifications import router as notifications_router
from assistant_emploi.web.offres import router as offres_router
from assistant_emploi.web.relecture import router as relecture_router
from assistant_emploi.web.saisie import ExtracteurDesReglages
from assistant_emploi.web.securite import installer_securite
from assistant_emploi.web.spa import installer_spa
from assistant_emploi.web.suggestions import router as suggestions_router
from assistant_emploi.web.suivi_candidatures import router as suivi_candidatures_router
from assistant_emploi.web.tri import router as tri_router


def create_app(
    job_queue: App | None = None,
    settings: Settings | None = None,
    depot: Depot | None = None,
    horloge: Horloge | None = None,
    push: Push | None = None,
    notation: Notation | None = None,
    extracteur: Extracteur | None = None,
    pages: Pages | None = None,
    registre_ats: RegistreAts | None = None,
) -> FastAPI:
    """`job_queue` : l'application procrastinate où web met les travaux en file ; par défaut,
    celle du Postgres de l'environnement. Sa connexion est ouverte au démarrage de l'app.
    `depot` : le port du Dépôt emploi, par défaut le client du service Dépôt des réglages.
    `push` : le port Web Push, par défaut l'adaptateur VAPID si les clés sont configurées, sinon
    aucun (les routes de push répondent 503).
    `notation` : le port d'envoi de scores à Langfuse (scores de relecture), par défaut celui des
    réglages, ou aucun sans Langfuse configuré.
    `extracteur`, `pages` et `registre_ats` : les ports d'extraction d'une Offre depuis un texte ou
    une URL ; par défaut, le Socle LLM des réglages (construit à la première utilisation),
    `httpx`, les API publiques des ATS et Workday CXS (règles de politesse des sites carrière)."""
    settings = settings or Settings()
    queue = job_queue or job_queue_depuis_url(settings.database_url)
    pages_httpx = None if pages else PagesHttpx()
    extraction = Extraction(
        extracteur=extracteur or ExtracteurDesReglages(settings),
        pages=pages or pages_httpx,
        registre_ats=registre_ats
        if registre_ats is not None
        else registre_par_lien(ClientRegule(TransportHttpx()), client_poli(get_engine)),
    )

    notation_du_processus = (
        notation if notation is not None else NotationLangfuse.depuis_reglages(settings)
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        with traces_du_processus(settings):
            try:
                async with queue.open_async():
                    yield
            finally:
                if isinstance(notation_du_processus, NotationLangfuse):
                    notation_du_processus.fermer()
                if pages_httpx:
                    await pages_httpx.aclose()

    app = FastAPI(title="Assistant emploi", lifespan=lifespan)
    installer_securite(app, settings)
    app.state.depot = depot or client_depot(settings)
    app.state.neko_url = settings.neko_url
    app.state.origines_extension = settings.origines_extension
    app.state.horloge = horloge or HorlogeReelle()
    app.state.job_queue = queue
    app.state.push = push or depuis_reglages(settings)
    app.state.notation = notation_du_processus
    app.state.extraction = extraction
    app.include_router(travaux.router(queue), prefix="/api")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(metriques_router)
    app.include_router(offres_router, prefix="/api")
    app.include_router(candidatures_router, prefix="/api")
    app.include_router(notifications_router, prefix="/api")
    app.include_router(messagerie_router, prefix="/api")
    app.include_router(suggestions_router, prefix="/api")
    app.include_router(suivi_candidatures_router, prefix="/api")
    app.include_router(tri_router, prefix="/api")
    app.include_router(relecture_router, prefix="/api")
    app.include_router(formulaire_router, prefix="/api")
    app.include_router(envoi_router, prefix="/api")
    app.include_router(navigateur_router, prefix="/api")
    app.include_router(fusion_router, prefix="/api")
    app.include_router(labels_router, prefix="/api")
    app.include_router(comparaisons_router, prefix="/api")
    installer_spa(app, settings.frontend_dist)  # en dernier : les routes d'API passent avant

    return app
