"""Le `pilote` (#64) : il consomme les ordres de la file Postgres et les exécute dans le
navigateur supervisé par un port CDP. Ici, une vraie file procrastinate en mémoire, un CDP
factice."""

import asyncio
from unittest.mock import Mock

import pytest
from procrastinate.testing import InMemoryConnector

from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import HorlogeReelle
from assistant_emploi.navigateur.factice import CdpFactice
from assistant_emploi.navigateur.pilote import NavigateurPerdu, construire_app, executer, veiller
from assistant_emploi.travaux import FILE_NAVIGATEUR, mettre_en_file_ouverture_offre
from assistant_emploi.worker.app import construire_app as construire_app_du_worker
from assistant_emploi.worker.app import demarrer_worker

URL = "https://boards.greenhouse.io/pixelia/jobs/4000001"
DOSSIER = "Pixelia_2026-12-01"


async def _piloter(connector: InMemoryConnector, cdp: CdpFactice, ordres) -> dict[int, str]:
    """Met `ordres` en file, laisse le pilote les consommer, renvoie le statut de chaque
    travail."""
    app = construire_app(connector, cdp)
    async with app.open_async():
        for ordre in ordres:
            await ordre(app)
        await app.run_worker_async(
            queues=[FILE_NAVIGATEUR], wait=False, install_signal_handlers=False, listen_notify=False
        )
        return {j.id: j.status for j in await app.job_manager.list_jobs_async()}


def test_l_ordre_ouvrir_l_offre_ouvre_un_nouvel_onglet_et_le_passe_au_worker():
    cdp = CdpFactice()
    connector = InMemoryConnector()

    asyncio.run(
        _piloter(connector, cdp, [lambda app: mettre_en_file_ouverture_offre(app, DOSSIER, URL)])
    )

    assert cdp.onglets == [URL]
    assert [
        (j["task_name"], j["queue_name"], j["status"], j["args"]) for j in connector.jobs.values()
    ] == [
        (
            "navigateur.ouvrir_offre",
            "navigateur",
            "succeeded",
            {
                "url": URL,
                "dossier": DOSSIER,
                "onglet": None,
            },
        ),
        (
            "redaction.onglet_ouvert",
            "interactif",
            "todo",
            {"dossier": DOSSIER, "onglet": "onglet-1"},
        ),
    ]


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "javascript:alert(1)", "chrome://policy", "x"]
)
def test_le_pilote_n_ouvre_que_des_urls_http_ou_https(url):
    cdp = CdpFactice()

    statuts = asyncio.run(
        _piloter(
            InMemoryConnector(),
            cdp,
            [lambda app: mettre_en_file_ouverture_offre(app, DOSSIER, url)],
        )
    )

    assert cdp.onglets == []
    assert list(statuts.values()) == ["failed"]


def test_le_worker_ne_prend_jamais_un_ordre_du_pilote():
    """Il ne joint pas le CDP : l'ordre attend le pilote, sans échouer chez le worker."""
    connector = InMemoryConnector()

    async def scenario() -> list[str]:
        app = construire_app_du_worker(connector, Heartbeats(Mock(), HorlogeReelle()), ())
        async with app.open_async():
            await mettre_en_file_ouverture_offre(app, DOSSIER, URL)
            await demarrer_worker(
                app, wait=False, install_signal_handlers=False, listen_notify=False
            )
            return [j.status for j in await app.job_manager.list_jobs_async()]

    assert asyncio.run(scenario()) == ["todo"]


def test_un_navigateur_qui_demarre_encore_fait_reessayer_l_ordre():
    cdp = CdpFactice(en_panne=True)

    statuts = asyncio.run(
        _piloter(
            InMemoryConnector(),
            cdp,
            [lambda app: mettre_en_file_ouverture_offre(app, DOSSIER, URL)],
        )
    )

    assert cdp.onglets == []
    assert list(statuts.values()) == ["todo"]


def test_le_pilote_s_arrete_quand_le_navigateur_reste_injoignable():
    """Si neko est recréé, le pilote reste sur l'ancien réseau : il sort, et Docker le relance sur
    le nouveau."""
    cdp = CdpFactice(joignable=[False, False, False])

    with pytest.raises(NavigateurPerdu):
        asyncio.run(veiller(cdp, intervalle=0, echecs_max=3))

    assert cdp.sondes == 3


def test_un_navigateur_qui_repond_de_nouveau_remet_le_compte_a_zero():
    cdp = CdpFactice(joignable=[False, False, True, False, False, True])

    async def veille_un_instant() -> None:
        await asyncio.wait_for(veiller(cdp, intervalle=0, echecs_max=3), timeout=0.2)

    with pytest.raises(TimeoutError):
        asyncio.run(veille_un_instant())


class _Sorties:
    """Remplace `os._exit` : note le code, ne tue pas le test."""

    def __init__(self) -> None:
        self.codes: list[int] = []

    def __call__(self, code: int) -> None:
        self.codes.append(code)


def _executer(cdp: CdpFactice, sorties: _Sorties, *, worker_en_echec: bool = False) -> int:
    async def scenario() -> int:
        app = construire_app(InMemoryConnector(), cdp)
        if worker_en_echec:

            async def worker_qui_tombe(**_) -> None:
                raise ConnectionError("postgres perdu")

            app.run_worker_async = worker_qui_tombe  # type: ignore[method-assign]
        return await asyncio.wait_for(
            executer(app, cdp, intervalle=0.01, echecs_max=3, sortie=sorties), timeout=5
        )

    return asyncio.run(scenario())


def test_un_worker_qui_s_arrete_sur_une_exception_fait_sortir_le_pilote_en_erreur(caplog):
    sorties = _Sorties()

    code = _executer(CdpFactice(), sorties, worker_en_echec=True)

    assert code == 1
    assert "postgres perdu" in caplog.text


def test_une_veille_qui_plante_fait_sortir_le_pilote_en_erreur(caplog):
    class SondeCassee(CdpFactice):
        async def joignable(self) -> bool:
            raise ValueError("sonde cassée")

    code = _executer(SondeCassee(), _Sorties())

    assert code == 1
    assert "sonde cassée" in caplog.text


def test_un_navigateur_perdu_sort_sans_attendre_le_worker():
    sorties = _Sorties()

    _executer(CdpFactice(en_panne=True), sorties)

    assert sorties.codes == [1]
