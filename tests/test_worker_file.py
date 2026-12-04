"""La file de travaux sur un vrai PostgreSQL.

Ces tests exigent `TEST_DATABASE_URL` (un serveur PostgreSQL dont l'utilisateur peut créer des
bases) ; ils sont ignorés sinon. Chaque test migre une base neuve avec Alembic.
"""

import asyncio
import os
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from procrastinate import PsycopgConnector
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url

from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.worker.app import construire_app, demarrer_worker
from assistant_emploi.worker.planification import TachePlanifiee
from assistant_emploi.worker.reprise import reprendre_travaux_abandonnes

RACINE = Path(__file__).resolve().parents[1]
URL_ADMIN = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(URL_ADMIN is None, reason="TEST_DATABASE_URL non défini")

INSTANT = datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)


@pytest.fixture
def base(monkeypatch):
    """URL SQLAlchemy d'une base PostgreSQL migrée jusqu'à head, supprimée après le test."""
    admin = create_engine(URL_ADMIN, isolation_level="AUTOCOMMIT")
    nom = f"test_{uuid.uuid4().hex[:12]}"
    with admin.connect() as connexion:
        connexion.exec_driver_sql(f'CREATE DATABASE "{nom}"')
    url = make_url(URL_ADMIN).set(database=nom).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config(str(RACINE / "alembic.ini")), "head")
    yield url
    with admin.connect() as connexion:
        connexion.exec_driver_sql(f'DROP DATABASE "{nom}" WITH (FORCE)')
    admin.dispose()


def _conninfo(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def _app(url: str, taches: tuple[TachePlanifiee, ...] = ()):
    engine = create_engine(url)
    heartbeats = Heartbeats(engine, HorlogeReglable(INSTANT))
    app = construire_app(PsycopgConnector(conninfo=_conninfo(url)), heartbeats, taches)
    return app, heartbeats


async def _travailler(app, **options):
    await app.run_worker_async(
        wait=False, install_signal_handlers=False, listen_notify=False, **options
    )


async def _statuts(app) -> dict[str, str]:
    jobs = await app.job_manager.list_jobs_async()
    return {j.task_name: j.status for j in jobs}


def test_un_travail_mis_en_file_est_execute_par_le_worker(base):
    app, _ = _app(base)
    executes = []

    @app.task(name="test.noter")
    async def noter(valeur: str) -> None:
        executes.append(valeur)

    async def scenario():
        async with app.open_async():
            await noter.defer_async(valeur="bonjour")
            await _travailler(app)
            return await _statuts(app)

    assert asyncio.run(scenario()) == {"test.noter": "succeeded"}
    assert executes == ["bonjour"]


def test_une_tache_planifiee_reussie_met_a_jour_son_heartbeat(base):
    async def reussir(app) -> None:
        return None

    app, heartbeats = _app(base, (TachePlanifiee("reussite", "0 9 * * *", reussir),))

    async def scenario():
        async with app.open_async():
            await app.configure_task(name="planifiee.reussite").defer_async(timestamp=0)
            await _travailler(app)

    asyncio.run(scenario())

    assert heartbeats.derniere_reussite("reussite") == INSTANT


def test_une_tache_planifiee_en_echec_ne_met_pas_a_jour_son_heartbeat(base):
    async def echouer(app) -> None:
        raise RuntimeError("panne de la source")

    app, heartbeats = _app(base, (TachePlanifiee("echec", "0 9 * * *", echouer),))

    async def scenario():
        async with app.open_async():
            await app.configure_task(name="planifiee.echec").defer_async(timestamp=0)
            await _travailler(app)
            return await _statuts(app)

    assert asyncio.run(scenario()) == {"planifiee.echec": "failed"}
    assert heartbeats.derniere_reussite("echec") is None


def test_les_taches_planifiees_sont_declarees_en_heure_de_paris(base):
    async def rien(app) -> None:
        return None

    app, _ = _app(base, (TachePlanifiee("matin", "0 9 * * *", rien),))

    periodiques = app.periodic_registry.periodic_tasks.values()
    declarees = {p.task.name: (p.cron, p.tzinfo) for p in periodiques}

    assert declarees["planifiee.matin"] == ("0 9 * * *", PARIS)


def test_deux_workers_ne_prennent_jamais_le_meme_travail(base):
    app, _ = _app(base)
    prises: list[int] = []

    @app.task(name="test.prendre")
    async def prendre(numero: int) -> None:
        await asyncio.sleep(0.05)
        prises.append(numero)

    async def scenario():
        async with app.open_async():
            for numero in range(20):
                await prendre.defer_async(numero=numero)
            await asyncio.gather(
                _travailler(app, name="a", concurrency=2),
                _travailler(app, name="b", concurrency=2),
            )
            return await _statuts(app)

    statuts = asyncio.run(scenario())

    assert sorted(prises) == list(range(20))
    assert statuts == {"test.prendre": "succeeded"}


def test_un_travail_abandonne_par_un_worker_mort_est_repris(base):
    app, _ = _app(base)
    executes = []

    @app.task(name="test.survivre")
    async def survivre() -> None:
        executes.append("fait")

    async def scenario():
        async with app.open_async():
            await survivre.defer_async()
            # Un worker prend le travail puis meurt : le travail reste « doing », le worker
            # ne donne plus de heartbeat.
            mort = await app.job_manager.register_worker()
            await app.job_manager.fetch_job(queues=None, worker_id=mort)
            await app.connector.execute_query_async(
                "UPDATE procrastinate_workers SET last_heartbeat = now() - interval '1 hour'"
            )
            avant = await _statuts(app)
            await demarrer_worker(
                app, wait=False, install_signal_handlers=False, listen_notify=False
            )
            return avant, await _statuts(app)

    avant, apres = asyncio.run(scenario())

    assert avant == {"test.survivre": "doing"}
    assert apres == {"test.survivre": "succeeded"}
    assert executes == ["fait"]


def test_un_travail_dont_le_worker_a_encore_un_heartbeat_frais_nest_pas_repris(base):
    app, _ = _app(base)
    executes = []

    @app.task(name="test.encours")
    async def encours() -> None:
        executes.append("fait")

    async def scenario():
        async with app.open_async():
            await encours.defer_async()
            vivant = await app.job_manager.register_worker()
            await app.job_manager.fetch_job(queues=None, worker_id=vivant)
            await _travailler(app)
            return await _statuts(app)

    assert asyncio.run(scenario()) == {"test.encours": "doing"}
    assert executes == []


def test_une_tache_planifiee_qui_depasse_son_delai_echoue_sans_heartbeat(base):
    async def bloquer(app) -> None:
        await asyncio.sleep(30)

    app, heartbeats = _app(base, (TachePlanifiee("lente", "0 9 * * *", bloquer, delai_max=0.1),))

    async def scenario():
        async with app.open_async():
            await app.configure_task(name="planifiee.lente").defer_async(timestamp=0)
            await _travailler(app)
            return await _statuts(app)

    assert asyncio.run(scenario()) == {"planifiee.lente": "failed"}
    assert heartbeats.derniere_reussite("lente") is None


def test_un_worker_silencieux_depuis_moins_de_cinq_minutes_n_est_pas_considere_mort(base):
    app, _ = _app(base)
    executes = []

    @app.task(name="test.bloque")
    async def bloque() -> None:
        executes.append("fait")

    async def scenario():
        async with app.open_async():
            await bloque.defer_async()
            lent = await app.job_manager.register_worker()
            await app.job_manager.fetch_job(queues=None, worker_id=lent)
            await app.connector.execute_query_async(
                "UPDATE procrastinate_workers SET last_heartbeat = now() - interval '2 minutes'"
            )
            await demarrer_worker(
                app, wait=False, install_signal_handlers=False, listen_notify=False
            )
            return await _statuts(app)

    assert asyncio.run(scenario()) == {"test.bloque": "doing"}
    assert executes == []


def test_une_reprise_en_echec_sur_un_travail_n_empeche_pas_de_reprendre_les_autres(
    base, monkeypatch, caplog
):
    app, _ = _app(base)

    @app.task(name="test.repris")
    async def repris(numero: int) -> None:
        return None

    async def scenario():
        async with app.open_async():
            for numero in range(2):
                await repris.defer_async(numero=numero)
            mort = await app.job_manager.register_worker()
            while await app.job_manager.fetch_job(queues=None, worker_id=mort):
                pass
            await app.connector.execute_query_async(
                "UPDATE procrastinate_workers SET last_heartbeat = now() - interval '1 hour'"
            )
            retry = app.job_manager.retry_job
            appels = []

            async def retry_qui_echoue_une_fois(job, *args, **kwargs):
                appels.append(job.id)
                if len(appels) == 1:  # un autre processus a repris ce travail entre-temps
                    raise RuntimeError("le travail n'est plus à l'état doing")
                await retry(job, *args, **kwargs)

            monkeypatch.setattr(app.job_manager, "retry_job", retry_qui_echoue_une_fois)
            repris_ok = await reprendre_travaux_abandonnes(app)
            return repris_ok, len(appels)

    repris_ok, tentatives = asyncio.run(scenario())

    assert (repris_ok, tentatives) == (1, 2)
    assert "n'est plus à l'état doing" in caplog.text


def test_alembic_check_ne_voit_aucune_derive_apres_upgrade_head(base):
    command.check(Config(str(RACINE / "alembic.ini")))


def test_les_migrations_redescendent_et_remontent_sur_postgresql(base):
    config = Config(str(RACINE / "alembic.ini"))

    command.downgrade(config, "base")
    command.upgrade(config, "head")

    command.check(config)


def test_la_migration_du_contrat_et_du_teletravail_fait_l_aller_retour_sur_postgresql(base):
    config = Config(str(RACINE / "alembic.ini"))
    moteur = create_engine(base)

    def colonnes() -> set[str]:
        return {c["name"] for c in inspect(moteur).get_columns("offre_canonique")}

    assert {"contrat", "teletravail"} <= colonnes()
    with moteur.begin() as connexion:
        connexion.exec_driver_sql(
            "INSERT INTO offre_canonique (entreprise, titre, ville, contrat, teletravail, "
            "creee_le, derniere_vue_le) VALUES ('Acme', 'Data', '', 'cdi', 'hybride', now(), now())"
        )

    command.downgrade(config, "0011")
    assert not {"contrat", "teletravail"} & colonnes()

    command.upgrade(config, "head")
    assert {"contrat", "teletravail"} <= colonnes()
    with moteur.connect() as connexion:
        ligne = connexion.exec_driver_sql(
            "SELECT entreprise, contrat, teletravail FROM offre_canonique"
        )
        assert ligne.one() == (
            "Acme",
            None,
            None,
        )  # l'Offre survit, ses champs redeviennent inconnus
    command.check(config)
    moteur.dispose()
