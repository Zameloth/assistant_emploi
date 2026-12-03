"""Adaptateur réel du port `Push` (Web Push, VAPID), contre un faux service de push local :
la requête chiffrée part réellement en HTTP, seul le service de push est simulé."""

import base64
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid

from assistant_emploi.notifications.port import AbonnementExpire, Destinataire, Notification
from assistant_emploi.notifications.vapid import generer_cles
from assistant_emploi.notifications.webpush import PushWebPush


def _b64url(octets: bytes) -> str:
    return base64.urlsafe_b64encode(octets).rstrip(b"=").decode()


def test_les_cles_vapid_generees_forment_une_paire_utilisable():
    publique, privee = generer_cles()

    cle = Vapid.from_raw(privee.encode())

    point = cle.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    assert _b64url(point) == publique


class _ServicePush:
    """Un faux service de push local : répond `statut` et garde les requêtes reçues."""

    def __init__(self, statut: int) -> None:
        self.requetes: list[dict] = []
        service = self

        class Gestionnaire(BaseHTTPRequestHandler):
            def do_POST(self):
                taille = int(self.headers.get("Content-Length", 0))
                service.requetes.append(
                    {
                        "entetes": {k.lower(): v for k, v in self.headers.items()},
                        "corps": self.rfile.read(taille),
                    }
                )
                self.send_response(statut)
                self.end_headers()

            def log_message(self, *args):
                pass

        self._serveur = HTTPServer(("127.0.0.1", 0), Gestionnaire)
        threading.Thread(target=self._serveur.serve_forever, daemon=True).start()

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self._serveur.server_port}/push/abc"

    def arreter(self) -> None:
        self._serveur.shutdown()
        self._serveur.server_close()


@pytest.fixture
def service_push(request):
    services = []

    def _creer(statut: int) -> _ServicePush:
        services.append(_ServicePush(statut))
        return services[-1]

    yield _creer
    for service in services:
        service.arreter()


def _destinataire(endpoint: str) -> Destinataire:
    """Les clés d'un navigateur : une paire P-256 et un secret d'authentification."""
    cle = ec.generate_private_key(ec.SECP256R1())
    publique = cle.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return Destinataire(endpoint, p256dh=_b64url(publique), auth=_b64url(os.urandom(16)))


NOTIFICATION = Notification(titre="Digest", corps="3 nouvelles Offres", url="/offres/12")


def _push() -> PushWebPush:
    _, privee = generer_cles()
    return PushWebPush(cle_privee=privee, sujet="mailto:test@example.org")


def test_envoie_une_requete_chiffree_signee_vapid(service_push):
    service = service_push(201)

    _push().envoyer(_destinataire(service.endpoint), NOTIFICATION)

    (requete,) = service.requetes
    assert requete["entetes"]["authorization"].startswith("vapid ")
    assert requete["entetes"]["content-encoding"] == "aes128gcm"
    assert b"Digest" not in requete["corps"]


@pytest.mark.parametrize("statut", [404, 410])
def test_un_abonnement_inconnu_du_service_de_push_est_signale_expire(service_push, statut):
    service = service_push(statut)

    with pytest.raises(AbonnementExpire):
        _push().envoyer(_destinataire(service.endpoint), NOTIFICATION)


def test_une_autre_erreur_du_service_de_push_remonte(service_push):
    service = service_push(500)

    with pytest.raises(Exception) as erreur:
        _push().envoyer(_destinataire(service.endpoint), NOTIFICATION)

    assert not isinstance(erreur.value, AbonnementExpire)


def test_la_notification_porte_un_ttl_et_une_urgence_par_defaut(service_push):
    service = service_push(201)

    _push().envoyer(_destinataire(service.endpoint), NOTIFICATION)

    entetes = service.requetes[0]["entetes"]
    assert entetes["ttl"] == str(24 * 3600)
    assert entetes["urgency"] == "normal"


def test_le_ttl_et_l_urgence_sont_ceux_de_la_notification(service_push):
    service = service_push(201)
    urgente = Notification(titre="t", corps="c", url="/", ttl=600, urgence="high")

    _push().envoyer(_destinataire(service.endpoint), urgente)

    entetes = service.requetes[0]["entetes"]
    assert (entetes["ttl"], entetes["urgency"]) == ("600", "high")
