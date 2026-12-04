"""Au démarrage, le worker dit si le push est désactivé : sinon, aucune trace de l'absence."""

import logging

from assistant_emploi.config import Settings
from assistant_emploi.worker.app import signaler_le_push


def test_sans_cles_vapid_le_worker_signale_que_le_push_est_desactive(caplog):
    with caplog.at_level(logging.INFO, logger="assistant_emploi.worker.app"):
        signaler_le_push(Settings(_env_file=None))

    assert [r.levelno for r in caplog.records] == [logging.INFO]
    assert "push désactivé" in caplog.text
    assert "VAPID" in caplog.text


def test_avec_cles_vapid_ou_en_demo_rien_n_est_signale(caplog):
    configure = Settings(
        _env_file=None, vapid_private_key="cle-synthetique", vapid_sujet="mailto:x@example.org"
    )
    demo = Settings(_env_file=None, auth_mode="demo")

    with caplog.at_level(logging.INFO, logger="assistant_emploi.worker.app"):
        signaler_le_push(configure)
        signaler_le_push(demo)

    assert caplog.records == []
