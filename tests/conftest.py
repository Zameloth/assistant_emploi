import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.depot.api import create_app as create_app_depot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.web.app import create_app

RACINE = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """Base SQLite jetable, schéma monté par les migrations Alembic."""
    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config(str(RACINE / "alembic.ini")), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def settings_dev(tmp_path) -> Settings:
    """Réglages de l'app en mode `dev` (identité fixe), sans lire le `.env` local."""
    return Settings(_env_file=None, auth_mode="dev", frontend_dist=tmp_path / "sans-spa")


@pytest.fixture
def client_web(settings_dev):
    """Fabrique un client de test d'une app web en mode `dev`, qui parle comme le navigateur
    de la SPA (`Sec-Fetch-Site: same-origin`), pour passer le contrôle CSRF."""

    def _client(**options) -> TestClient:
        app = create_app(settings=settings_dev, **options)
        return TestClient(app, headers={"Sec-Fetch-Site": "same-origin"})

    return _client


@pytest.fixture
def creer_app(tmp_path):
    """Fabrique l'app web avec une file de travaux en mémoire et des réglages explicites
    (`Settings(**config)`, sans lire le `.env` local). Sans `frontend_dist`, la SPA est absente :
    un `frontend/dist` bâti en local ne doit pas changer le résultat des tests d'API."""

    def _creer(**config):
        config.setdefault("frontend_dist", tmp_path / "sans-spa")
        settings = Settings(_env_file=None, **config)
        return create_app(job_queue=App(connector=InMemoryConnector()), settings=settings)

    return _creer


@pytest.fixture
def session(engine):
    with Session(engine) as session:
        yield session


@pytest.fixture
def compter(engine):
    """Nombre de lignes validées en base pour un modèle."""

    def _compter(modele) -> int:
        with Session(engine) as session:
            return session.scalar(select(func.count()).select_from(modele))

    return _compter


def en_utc(moment: datetime) -> datetime:
    """SQLite rend des datetimes naïfs ; on les relit comme de l'UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


@pytest.fixture(scope="session")
def persona() -> Path:
    """Le Dépôt emploi factice du persona inventé (ADR 0004)."""
    return RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture
def url_depot(persona, tmp_path):
    """L'URL du service Dépôt du persona (API interne et façade MCP), servi par uvicorn."""
    serveur = uvicorn.Server(
        uvicorn.Config(
            create_app_depot(depot_factice(persona, tmp_path)),
            host="127.0.0.1",
            port=0,
            log_level="warning",
        )
    )
    fil = threading.Thread(target=serveur.run, daemon=True)
    fil.start()
    while not serveur.started:
        time.sleep(0.01)
    port = serveur.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    serveur.should_exit = True
    fil.join(timeout=5)


_CRITERE = {
    "critere": "stack",
    "appreciation": "colle",
    "justification": "Python et SQL au quotidien.",
    "citations_offre": ["Python, SQL"],
    "citations_fiches_projet": [],
}


@pytest.fixture
def evaluer(engine):
    """Enregistre une Offre fictive et son Adéquation ; renvoie l'identifiant de l'Offre."""

    def _evaluer(
        entreprise: str,
        *,
        verdict: str | None = "postuler",
        score: float | None = 72.0,
        alerte: bool = False,
        eliminee: bool = False,
        texte: str | None = "Nous cherchons un ingénieur data. Python, SQL.",
        evaluee_le: datetime = datetime(2026, 12, 2, 8, tzinfo=UTC),
    ) -> int:
        with Session(engine) as session, session.begin():
            offre = enregistrer_offre(
                session,
                source="Welcome to the Jungle",
                entreprise=entreprise,
                titre="Ingénieur data",
                ville="Paris",
                url=f"https://example.com/{entreprise.lower()}/1",
                texte=texte,
                vue_le=datetime(2026, 12, 1, tzinfo=UTC),
            ).offre
            complete = not eliminee
            session.add(
                Adequation(
                    offre_id=offre.id,
                    evaluee_le=evaluee_le,
                    etape="terminee",
                    version_prompt_pre_tri="pre_tri.v1",
                    modele_pre_tri="factice",
                    estimation=60,
                    champs={"titre": "Ingénieur data"},
                    eliminations=[{"critere": "contrat", "motif": "stage"}] if eliminee else [],
                    etape_elimination="pre_tri" if eliminee else None,
                    version_prompt="adequation_complete.v1" if complete else None,
                    modele="factice" if complete else None,
                    texte_complet=True if complete else None,
                    langue="fr" if complete else None,
                    criteres=[_CRITERE] if complete else None,
                    verdict=verdict if complete else None,
                    condition=None,
                    synthese="Un poste qui colle au Profil." if complete else None,
                    score=score if complete else None,
                    drapeau_incoherence=False if complete else None,
                    citations_introuvables=[] if complete else None,
                    alerte_immediate=alerte,
                )
            )
            return offre.id

    return _evaluer
