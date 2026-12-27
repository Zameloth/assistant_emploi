"""`/metrics` de web : les heartbeats des tâches planifiées, lus depuis Postgres (#139)."""

import asyncio
from datetime import datetime, timedelta

import pytest
from procrastinate.testing import InMemoryConnector
from prometheus_client.parser import text_string_to_metric_families

from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.worker import app as module_worker
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import TACHES_PLANIFIEES, TachePlanifiee

REUSSITE = "assistant_tache_derniere_reussite_timestamp_seconds"
ECHEANCE = "assistant_tache_prochaine_echeance_timestamp_seconds"
LIMITE = "assistant_tache_limite_timestamp_seconds"


def paris(*instant: int) -> datetime:
    return datetime(*instant, tzinfo=PARIS)


async def _rien(app) -> None:
    pass


async def _echec(app) -> None:
    raise RuntimeError("Bridge injoignable")


def _tache(nom="releve_imap", cron="5-55/10 6-22 * * *", executer=_rien, **options):
    return TachePlanifiee(nom, cron, executer, **options)


@pytest.fixture
def horloge():
    return HorlogeReglable(paris(2026, 12, 2, 9, 0))


@pytest.fixture
def heartbeats(engine_du_processus, horloge):
    return Heartbeats(engine_du_processus, horloge)


@pytest.fixture
def lire(heartbeats, client_web):
    """Lit les métriques des tâches comme Prometheus : {(métrique, tâche): valeur}."""

    def _lire() -> dict[tuple[str, str], float]:
        reponse = client_web().get("/metrics")
        assert reponse.status_code == 200
        assert reponse.headers["content-type"].startswith("text/plain")
        return {
            (e.name, e.labels["tache"]): e.value
            for famille in text_string_to_metric_families(reponse.text)
            for e in famille.samples
            if "tache" in e.labels
        }

    return _lire


def _declencher(heartbeats, tache) -> None:
    """Un déclenchement du cron, exécuté par un vrai worker procrastinate en mémoire."""
    app = construire_app(InMemoryConnector(), heartbeats, (tache,))

    async def scenario():
        async with app.open_async():
            await app.configure_task(name=f"planifiee.{tache.nom}").defer_async(timestamp=0)
            await app.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())


def test_une_tache_reussie_expose_sa_reussite_son_echeance_et_sa_limite(heartbeats, lire):
    tache = _tache(passages_manques=5, delai_max=600)
    heartbeats.declarer([tache])

    _declencher(heartbeats, tache)

    assert lire() == {
        (REUSSITE, "releve_imap"): paris(2026, 12, 2, 9, 0).timestamp(),
        (ECHEANCE, "releve_imap"): paris(2026, 12, 2, 9, 5).timestamp(),
        # Le 5e passage manqué (9 h 45), son délai maximal et 10 min de marge.
        (LIMITE, "releve_imap"): paris(2026, 12, 2, 10, 5).timestamp(),
    }


def test_une_tache_qui_echoue_garde_l_echeance_manquee(heartbeats, horloge, lire):
    tache = _tache()
    heartbeats.declarer([tache])
    _declencher(heartbeats, tache)

    horloge.avancer(timedelta(hours=2))
    _declencher(heartbeats, _tache(executer=_echec))

    assert lire()[ECHEANCE, "releve_imap"] == paris(2026, 12, 2, 9, 5).timestamp()


def test_la_nuit_l_echeance_est_celle_du_lendemain_matin(heartbeats, horloge, lire):
    tache = _tache()
    heartbeats.declarer([tache])
    horloge.avancer(timedelta(hours=13, minutes=56))  # 22 h 56, après la dernière Relève

    _declencher(heartbeats, tache)

    assert lire()[ECHEANCE, "releve_imap"] == paris(2026, 12, 3, 6, 5).timestamp()


def test_l_echeance_suit_l_heure_de_paris_au_passage_a_l_heure_d_ete(heartbeats, horloge, lire):
    horloge.avancer(paris(2027, 3, 27, 8, 0) - horloge.maintenant())
    heartbeats.declarer([_tache("digest", "0 8 * * *")])

    # Le 28 mars 2027, 8 h à Paris est 6 h UTC.
    attendu = datetime.fromisoformat("2027-03-28T06:00:00+00:00").timestamp()
    assert lire()[ECHEANCE, "digest"] == attendu


def test_une_tache_jamais_reussie_a_une_echeance_mais_pas_de_reussite(heartbeats, horloge, lire):
    heartbeats.declarer([_tache("digest", "0 8 * * *")])
    horloge.avancer(timedelta(days=3))
    heartbeats.declarer([_tache("digest", "0 8 * * *")])  # un redémarrage n'efface pas le retard

    metriques = lire()

    assert metriques[ECHEANCE, "digest"] == paris(2026, 12, 3, 8, 0).timestamp()
    assert (REUSSITE, "digest") not in metriques


def test_un_cron_deplace_ne_met_pas_la_tache_en_retard(heartbeats, horloge, lire):
    heartbeats.declarer([_tache("digest", "0 8 * * *")])
    heartbeats.enregistrer_reussite("digest")  # à 9 h

    horloge.avancer(timedelta(hours=3))
    heartbeats.declarer([_tache("digest", "0 10 * * *")])

    # 10 h est passé quand le worker redémarre à midi : le prochain Digest est celui de demain.
    assert lire()[ECHEANCE, "digest"] == paris(2026, 12, 3, 10, 0).timestamp()


def test_une_tache_retiree_du_worker_disparait_malgre_son_heartbeat(heartbeats, lire):
    heartbeats.declarer([_tache("ancienne"), _tache("digest", "0 8 * * *")])
    heartbeats.enregistrer_reussite("ancienne")

    heartbeats.declarer([_tache("digest", "0 8 * * *")])

    assert {tache for _, tache in lire()} == {"digest"}


def test_le_demarrage_du_worker_declare_toutes_ses_taches(lire, monkeypatch):
    async def sans_travailler(app):
        pass

    app = construire_app(InMemoryConnector(), None)
    monkeypatch.setattr(module_worker, "construire_app_depuis_l_environnement", lambda: app)
    monkeypatch.setattr(module_worker, "demarrer_worker", sans_travailler)

    asyncio.run(module_worker.lancer())

    metriques = lire()
    assert {t for nom, t in metriques if nom == ECHEANCE} == {t.nom for t in TACHES_PLANIFIEES}


def _limite(lire, heartbeats, horloge, nom: str, reussite: datetime) -> datetime:
    """La limite d'une vraie tâche du worker, réussie pour la dernière fois à `reussite`."""
    horloge.avancer(reussite - horloge.maintenant())
    heartbeats.declarer(TACHES_PLANIFIEES)
    heartbeats.enregistrer_reussite(nom)
    return datetime.fromtimestamp(lire()[LIMITE, nom], PARIS)


def test_la_releve_imap_est_signalee_apres_environ_une_heure_d_echecs(lire, heartbeats, horloge):
    limite = _limite(lire, heartbeats, horloge, "releve_imap", paris(2026, 12, 2, 9, 0))

    assert limite == paris(2026, 12, 2, 10, 5)  # premier échec à 9 h 05


def test_un_digest_manque_est_signale_dans_la_demi_heure(lire, heartbeats, horloge):
    limite = _limite(lire, heartbeats, horloge, "digest", paris(2026, 12, 2, 8, 1))

    assert limite == paris(2026, 12, 3, 8, 20)  # SLO : avant H+30 min (#21)


@pytest.mark.parametrize(
    ("nom", "reussite", "reprise"),
    [
        # La dernière réussite avant un dernier passage du soir en échec, puis le suivant.
        ("releve_imap", (2, 22, 46), (3, 6, 5)),
        ("detection_transitions", (2, 22, 49), (3, 6, 8)),
        ("devoilement_des_labels", (2, 22, 45), (3, 6, 4)),
        ("demo", (2, 20, 1), (3, 8, 0)),
        ("suggestions", (2, 19, 26), (3, 7, 25)),
        ("polling_entreprises_cibles", (2, 18, 2), (3, 8, 0)),
        ("reprise_travaux_abandonnes", (3, 2, 53), (3, 5, 2)),
        ("cache_candidatures", (3, 2, 52), (3, 5, 1)),
        # Une nuit manquée est rattrapée par la suivante.
        ("offres_ignorees", (2, 6, 11), (4, 6, 10)),
        ("reprise_travaux_abandonnes_3h", (2, 3, 43), (4, 3, 2)),
        ("reprise_travaux_abandonnes_4h", (2, 4, 58), (4, 4, 17)),
        ("cache_candidatures_3h", (2, 3, 42), (4, 3, 1)),
        ("cache_candidatures_4h", (2, 4, 57), (4, 4, 16)),
    ],
)
def test_un_dernier_passage_en_echec_attend_le_passage_suivant(
    lire, heartbeats, horloge, nom, reussite, reprise
):
    limite = _limite(lire, heartbeats, horloge, nom, paris(2026, 12, *reussite))

    assert limite > paris(2026, 12, *reprise)
