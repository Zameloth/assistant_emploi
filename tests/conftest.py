import os
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from pydantic_ai.models.wrapper import WrapperModel
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.factice import evaluer_offre_fictive
from assistant_emploi.collecte.alertes.liens import LiensDeSuiviFactice
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.depot.api import create_app as create_app_depot
from assistant_emploi.depot.brouillons import prefixe_contenu
from assistant_emploi.depot.client import ClientDepot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import load_coordonnees, load_profil
from assistant_emploi.llm import Etage, JournalCouts, SocleLLM
from assistant_emploi.llm.pseudonymes import Pseudonymes
from assistant_emploi.llm.socle import source_modeles
from assistant_emploi.redaction.donnees_personnelles import donnees_personnelles
from assistant_emploi.web.app import create_app

RACINE = Path(__file__).resolve().parents[1]

DEPOT_INJOIGNABLE = "http://127.0.0.1:9"
"""Refuse la connexion aussitôt : sans port `Depot` donné, `/metrics` interroge le service Dépôt
des réglages, dont le nom d'hôte par défaut (`depot`) partirait en résolution DNS."""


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
def engine_du_processus(engine):
    """La même base, que `get_engine()` (web, worker) lit aussi : son cache est vidé autour."""
    get_engine.cache_clear()
    yield engine
    get_engine.cache_clear()


@pytest.fixture(autouse=True)
def liens_de_suivi_sans_reseau(monkeypatch):
    """La lecture des alertes ne résout jamais un lien de suivi par le réseau dans les tests :
    sans `liens=`, elle reçoit un factice à table vide, et un lien qui irait au réseau met son
    message en erreur au lieu de partir. Le factice est rendu pour les tests qui le veulent."""
    factice = LiensDeSuiviFactice({})

    @contextmanager
    def sans_reseau(engine, horloge):
        yield factice

    monkeypatch.setattr(
        "assistant_emploi.collecte.alertes.lecture.liens_de_suivi_en_cache", sans_reseau
    )
    return factice


@pytest.fixture
def settings_dev(tmp_path) -> Settings:
    """Réglages de l'app en mode `dev` (identité fixe), sans lire le `.env` local."""
    return Settings(
        _env_file=None,
        auth_mode="dev",
        frontend_dist=tmp_path / "sans-spa",
        depot_api_url=DEPOT_INJOIGNABLE,
    )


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
        # Le TestClient se présente comme `testclient` : toute source, sauf test contraire.
        config.setdefault("sources_identite", "*")
        config.setdefault("depot_api_url", DEPOT_INJOIGNABLE)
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
def client_depot_http():
    """Fabrique le client HTTP réel du service Dépôt, servi en mémoire par son API interne."""

    def _client(service) -> ClientDepot:
        api = TestClient(create_app_depot(service))

        def servir(requete: httpx.Request) -> httpx.Response:
            reponse = api.request(
                requete.method,
                requete.url.path,
                params=requete.url.params,
                content=requete.content,
                headers=requete.headers,
            )
            return httpx.Response(
                reponse.status_code, headers=reponse.headers, content=reponse.content
            )

        return ClientDepot(
            httpx.Client(base_url="http://depot:8000", transport=httpx.MockTransport(servir))
        )

    return _client


@pytest.fixture
def servir_depot():
    """Fabrique l'URL d'un service Dépôt donné (API interne et façade MCP), servi par uvicorn."""
    serveurs = []

    def _servir(service) -> str:
        serveur = uvicorn.Server(
            uvicorn.Config(create_app_depot(service), host="127.0.0.1", port=0, log_level="warning")
        )
        fil = threading.Thread(target=serveur.run, daemon=True)
        fil.start()
        while not serveur.started:
            time.sleep(0.01)
        serveurs.append((serveur, fil))
        return f"http://127.0.0.1:{serveur.servers[0].sockets[0].getsockname()[1]}"

    yield _servir
    for serveur, fil in serveurs:
        serveur.should_exit = True
        fil.join(timeout=5)


@pytest.fixture
def url_depot(persona, tmp_path, servir_depot):
    """L'URL du service Dépôt du persona (API interne et façade MCP), servi par uvicorn."""
    return servir_depot(depot_factice(persona, tmp_path))


CASSETTES = RACINE / "tests" / "fixtures" / "llm" / "cassettes"


def _reglages_cassettes() -> Settings:
    mode = "enregistrement" if os.environ.get("ENREGISTRER_CASSETTES") == "1" else "cassette"
    # Effort fixé : les cassettes sont enregistrées à `low`, un LLM_EFFORT_* du shell n'y change
    # rien.
    return Settings(
        _env_file=None,
        llm_mode=mode,
        llm_cassettes=CASSETTES,
        llm_effort_triage="low",
        llm_effort_redaction="low",
    )


@pytest.fixture
def socle_sur_cassettes(engine):
    """Le Socle LLM de production, sur les cassettes du dépôt, pseudonymisé pour le persona.
    `ENREGISTRER_CASSETTES=1` (avec `OPENROUTER_API_KEY`) enregistre les cassettes manquantes
    par de vrais appels OpenRouter."""
    return SocleLLM.depuis_reglages(
        _reglages_cassettes(), engine, pseudonymes=pseudonymes_du_persona
    )


class _ModeleEspion(WrapperModel):
    def __init__(self, modele, recues: list[str]):
        super().__init__(modele)
        self._recues = recues

    async def request(self, messages, model_settings, model_request_parameters):
        self._recues.append(f"{messages!r}\n{model_request_parameters!r}")
        return await super().request(messages, model_settings, model_request_parameters)


class _ModelesEspions:
    def __init__(self, source, recues: list[str]):
        self._source = source
        self._recues = recues

    def modele(self, etage, prompt):
        return _ModeleEspion(self._source.modele(etage, prompt), self._recues)


@pytest.fixture
def espion_sur_cassettes(engine):
    """`socle_sur_cassettes`, et la liste de ce que chaque requête envoie au fournisseur
    (messages, instructions, outils), après pseudonymisation."""
    reglages = _reglages_cassettes()
    recues: list[str] = []
    socle = SocleLLM(
        _ModelesEspions(source_modeles(reglages), recues),
        JournalCouts(engine),
        efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
        pseudonymes=pseudonymes_du_persona,
    )
    return socle, recues


class _DepotDuPersona:
    """Ce que la pseudonymisation lit du Dépôt, pris directement dans les fichiers du persona."""

    def __init__(self, racine: Path):
        self._racine = racine

    def coordonnees(self):
        return load_coordonnees(self._racine / "lettre_motivation" / "profil.tex")

    def profil(self, langue: str = "fr") -> str:
        return load_profil(self._racine / "cv" / f"{prefixe_contenu(langue)}.tex")


def pseudonymes_du_persona() -> Pseudonymes:
    """Les Pseudonymes du persona, comme la production les lit au Dépôt."""
    return Pseudonymes(donnees_personnelles(_DepotDuPersona(RACINE / "tests/fixtures/persona")))


@pytest.fixture
def evaluer(engine):
    """Enregistre une Offre fictive et son Adéquation (`evaluer_offre_fictive`) ; renvoie
    l'identifiant de l'Offre."""

    def _evaluer(entreprise: str, **options) -> int:
        with Session(engine) as session, session.begin():
            return evaluer_offre_fictive(session, entreprise, **options)

    return _evaluer


@pytest.fixture
def a_l_aveugle(engine):
    """Fait tirer au sort une Offre d'alerte déjà évaluée (`evaluer`) : elle est montrée sans rien
    de son Adéquation jusqu'à son premier geste. Renvoie l'identifiant de l'Offre."""
    from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
    from assistant_emploi.horloge import PARIS, HorlogeReglable

    def _tirer(offre_id: int, origine: str = "alerte") -> int:
        """`origine="tirage"` : l'Offre tirée par la commande ponctuelle (#103)."""
        with Session(engine) as session, session.begin():
            ajouter_a_labelliser(
                session,
                offre_id,
                f"{origine}_{offre_id}",
                HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)),
                origine=origine,
            )
        return offre_id

    return _tirer
