"""API Web Push : clé publique VAPID, abonnement d'un appareil, notification de test."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.models import AbonnementPush
from assistant_emploi.web.app import create_app

ABONNEMENT = {
    "endpoint": "https://push.example/a",
    "keys": {"p256dh": "cle-p256dh", "auth": "secret-auth"},
    "libelle": "iPhone",
}


@pytest.fixture
def push() -> PushFactice:
    return PushFactice()


@pytest.fixture
def creer_client(engine, tmp_path, push):
    def _creer(**reglages) -> TestClient:
        settings = Settings(
            _env_file=None, auth_mode="dev", frontend_dist=tmp_path / "sans-spa", **reglages
        )
        app = create_app(
            settings=settings,
            push=push,
            horloge=HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)),
        )

        def session_de_test():
            with Session(engine) as session:
                yield session

        app.dependency_overrides[get_session] = session_de_test
        return TestClient(app, headers={"Sec-Fetch-Site": "same-origin"})

    return _creer


@pytest.fixture
def client(creer_client):
    return creer_client(vapid_public_key="BCLEPUBLIQUE")


def test_la_cle_publique_vapid_est_servie_au_navigateur(client):
    reponse = client.get("/api/push/cle-publique")

    assert reponse.status_code == 200
    assert reponse.json() == {"cle": "BCLEPUBLIQUE"}


def test_sans_cle_vapid_configuree_les_routes_de_push_repondent_503(creer_client):
    sans_cle = creer_client()

    assert sans_cle.get("/api/push/cle-publique").status_code == 503


def test_un_appareil_s_abonne_et_son_abonnement_est_stocke(client, engine):
    reponse = client.post("/api/push/abonnements", json=ABONNEMENT)

    assert reponse.status_code == 201
    with Session(engine) as session:
        (abonnement,) = session.query(AbonnementPush).all()
    assert (abonnement.endpoint, abonnement.p256dh, abonnement.auth, abonnement.libelle) == (
        "https://push.example/a",
        "cle-p256dh",
        "secret-auth",
        "iPhone",
    )
    assert abonnement.cree_le.replace(tzinfo=None) == datetime(2026, 12, 3, 9)


def test_la_notification_de_test_part_vers_les_appareils_abonnes(client, push):
    client.post("/api/push/abonnements", json=ABONNEMENT)

    reponse = client.post("/api/push/test")

    assert reponse.status_code == 200
    assert reponse.json() == {"envoyees": 1, "purgees": 0}
    (envoi,) = push.envoyees
    assert envoi.destinataire.endpoint == "https://push.example/a"
    assert envoi.notification.url == "/labels"


def test_la_notification_de_test_purge_les_abonnements_expires(client, push, engine):
    client.post("/api/push/abonnements", json=ABONNEMENT)
    push.expirer("https://push.example/a")

    reponse = client.post("/api/push/test")

    assert reponse.json() == {"envoyees": 0, "purgees": 1}
    with Session(engine) as session:
        assert session.query(AbonnementPush).count() == 0


def test_se_desabonner_supprime_l_abonnement_de_l_appareil(client, engine):
    client.post("/api/push/abonnements", json=ABONNEMENT)

    reponse = client.request(
        "DELETE", "/api/push/abonnements", json={"endpoint": ABONNEMENT["endpoint"]}
    )

    assert reponse.status_code == 204
    with Session(engine) as session:
        assert session.query(AbonnementPush).count() == 0
