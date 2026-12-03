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
    "endpoint": "https://fcm.googleapis.com/fcm/send/a",
    "keys": {"p256dh": "cle-p256dh", "auth": "secret-auth"},
    "libelle": "iPhone",
}


@pytest.fixture
def push() -> PushFactice:
    return PushFactice()


@pytest.fixture
def creer_client(engine, tmp_path, push):
    def _creer(sans_push: bool = False, **reglages) -> TestClient:
        settings = Settings(
            _env_file=None, auth_mode="dev", frontend_dist=tmp_path / "sans-spa", **reglages
        )
        app = create_app(
            settings=settings,
            push=None if sans_push else push,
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
    sans_cle = creer_client(sans_push=True)

    assert sans_cle.get("/api/push/cle-publique").status_code == 503
    assert sans_cle.post("/api/push/abonnements", json=ABONNEMENT).status_code == 503
    assert sans_cle.post("/api/push/test").status_code == 503


def test_un_appareil_s_abonne_et_son_abonnement_est_stocke(client, engine):
    reponse = client.post("/api/push/abonnements", json=ABONNEMENT)

    assert reponse.status_code == 201
    with Session(engine) as session:
        (abonnement,) = session.query(AbonnementPush).all()
    assert (abonnement.endpoint, abonnement.p256dh, abonnement.auth, abonnement.libelle) == (
        "https://fcm.googleapis.com/fcm/send/a",
        "cle-p256dh",
        "secret-auth",
        "iPhone",
    )
    assert abonnement.cree_le.replace(tzinfo=None) == datetime(2026, 12, 3, 9)


def test_la_notification_de_test_part_vers_les_appareils_abonnes(client, push):
    client.post("/api/push/abonnements", json=ABONNEMENT)

    reponse = client.post("/api/push/test")

    assert reponse.status_code == 200
    assert reponse.json() == {"envoyees": 1, "purgees": 0, "echecs": 0}
    (envoi,) = push.envoyees
    assert envoi.destinataire.endpoint == "https://fcm.googleapis.com/fcm/send/a"
    assert envoi.notification.url == "/a-confirmer/1"


def test_la_notification_de_test_purge_les_abonnements_expires(client, push, engine):
    client.post("/api/push/abonnements", json=ABONNEMENT)
    push.expirer("https://fcm.googleapis.com/fcm/send/a")

    reponse = client.post("/api/push/test")

    assert reponse.json() == {"envoyees": 0, "purgees": 1, "echecs": 0}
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


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/a",
        "https://127.0.0.1/push",
        "https://[::1]/push",
        "https://localhost/push",
        "https://depot/push",
        "https://web:8000/push",
        "https://169.254.169.254/latest/meta-data",
        "https://evil.example/push",
        "https://fcm.googleapis.com.evil.example/push",
        "https://user:pass@fcm.googleapis.com/push",
        "https://fcm.googleapis.com/" + "a" * 3000,
    ],
)
def test_un_endpoint_qui_n_est_pas_un_service_de_push_public_est_refuse(client, engine, endpoint):
    reponse = client.post("/api/push/abonnements", json={**ABONNEMENT, "endpoint": endpoint})

    assert reponse.status_code == 422
    with Session(engine) as session:
        assert session.query(AbonnementPush).count() == 0


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://fcm.googleapis.com/fcm/send/abc",
        "https://web.push.apple.com/QWxhZGRpbjpvcGVu",
        "https://updates.push.services.mozilla.com/wpush/v2/abc",
        "https://db5p.notify.windows.com/w/?token=abc",
    ],
)
def test_les_services_de_push_des_navigateurs_sont_acceptes(client, endpoint):
    reponse = client.post("/api/push/abonnements", json={**ABONNEMENT, "endpoint": endpoint})

    assert reponse.status_code == 201


def test_les_hotes_de_push_acceptes_sont_configurables(creer_client):
    client = creer_client(vapid_public_key="B", push_hotes_autorises="push.interne.example")

    interne = {**ABONNEMENT, "endpoint": "https://push.interne.example/a"}
    assert client.post("/api/push/abonnements", json=interne).status_code == 201
    assert client.post("/api/push/abonnements", json=ABONNEMENT).status_code == 422


def test_une_panne_sur_un_appareil_est_comptee_sans_faire_echouer_la_notification_de_test(
    client, push
):
    client.post("/api/push/abonnements", json=ABONNEMENT)
    push.echouer(ABONNEMENT["endpoint"], ConnectionError("réseau"))

    reponse = client.post("/api/push/test")

    assert reponse.status_code == 200
    assert reponse.json() == {"envoyees": 0, "purgees": 0, "echecs": 1}
