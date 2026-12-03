"""Notifications Web Push : abonnements par appareil, envoi à tous, purge des abonnements expirés.

Le seam est le service `notifications` (abonner, envoyer à tous) devant le port `Push`, avec
l'adaptateur factice ; l'API HTTP et l'adaptateur réel ont leurs propres tests plus bas.
"""

from datetime import UTC, datetime

import pytest

from assistant_emploi.config import Settings
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.models import AbonnementPush
from assistant_emploi.notifications.port import Destinataire, Notification
from assistant_emploi.notifications.reglages import depuis_reglages
from assistant_emploi.notifications.service import abonner, envoyer_a_tous
from assistant_emploi.notifications.vapid import generer_cles
from assistant_emploi.notifications.webpush import PushWebPush

MAINTENANT = datetime(2026, 12, 3, 9, tzinfo=UTC)
NOTIFICATION = Notification(titre="Digest", corps="3 nouvelles Offres", url="/offres/12")


@pytest.fixture
def push() -> PushFactice:
    return PushFactice()


def test_une_notification_part_vers_tous_les_appareils_abonnes(session, push):
    abonner(
        session,
        Destinataire("https://push.example/a", "pa", "aa"),
        libelle="iPhone",
        maintenant=MAINTENANT,
    )
    abonner(
        session,
        Destinataire("https://push.example/b", "pb", "ab"),
        libelle="Mac",
        maintenant=MAINTENANT,
    )

    resultat = envoyer_a_tous(session, push, NOTIFICATION, maintenant=MAINTENANT)

    assert [(e.destinataire.endpoint, e.notification) for e in push.envoyees] == [
        ("https://push.example/a", NOTIFICATION),
        ("https://push.example/b", NOTIFICATION),
    ]
    assert (resultat.envoyees, resultat.purgees) == (2, 0)


def test_un_abonnement_expire_est_purge_et_les_autres_recoivent(session, push, compter):
    for lettre in "ab":
        abonner(
            session,
            Destinataire(f"https://push.example/{lettre}", "p", "a"),
            libelle=lettre,
            maintenant=MAINTENANT,
        )
    session.commit()
    push.expirer("https://push.example/a")

    resultat = envoyer_a_tous(session, push, NOTIFICATION, maintenant=MAINTENANT)
    session.commit()

    assert [e.destinataire.endpoint for e in push.envoyees] == ["https://push.example/b"]
    assert (resultat.envoyees, resultat.purgees) == (1, 1)
    assert compter(AbonnementPush) == 1


def test_le_dernier_succes_est_note_pour_chaque_appareil_atteint(session, push):
    abonnement = abonner(
        session,
        Destinataire("https://push.example/a", "p", "a"),
        libelle="iPhone",
        maintenant=MAINTENANT,
    )
    assert abonnement.dernier_succes_le is None
    plus_tard = datetime(2026, 12, 4, 9, tzinfo=UTC)

    envoyer_a_tous(session, push, NOTIFICATION, maintenant=plus_tard)

    assert abonnement.dernier_succes_le == plus_tard


def test_reabonner_le_meme_appareil_met_a_jour_ses_cles_sans_doublon(session, compter):
    premier = abonner(
        session,
        Destinataire("https://push.example/a", "ancienne", "a"),
        libelle="iPhone",
        maintenant=MAINTENANT,
    )
    second = abonner(
        session,
        Destinataire("https://push.example/a", "nouvelle", "b"),
        libelle="iPhone 15",
        maintenant=MAINTENANT,
    )
    session.commit()

    assert second.id == premier.id
    assert (second.p256dh, second.auth, second.libelle) == ("nouvelle", "b", "iPhone 15")
    assert compter(AbonnementPush) == 1


def test_une_erreur_sur_un_appareil_n_interrompt_pas_l_envoi_aux_autres(
    session, push, compter, caplog
):
    for lettre in "abc":
        abonner(
            session,
            Destinataire(f"https://push.example/{lettre}", "p", "secret-auth"),
            libelle=lettre,
            maintenant=MAINTENANT,
        )
    push.expirer("https://push.example/a")
    push.echouer("https://push.example/b", ConnectionError("https://push.example/b injoignable"))

    with caplog.at_level("WARNING"):
        resultat = envoyer_a_tous(session, push, NOTIFICATION, maintenant=MAINTENANT)
    session.commit()

    assert [e.destinataire.endpoint for e in push.envoyees] == ["https://push.example/c"]
    assert (resultat.envoyees, resultat.purgees, resultat.echecs) == (1, 1, 1)
    assert compter(AbonnementPush) == 2  # la purge de `a` est conservée, `b` reste abonné
    assert "ConnectionError" in caplog.text
    assert "push.example" not in caplog.text and "secret-auth" not in caplog.text


@pytest.fixture
def cles_vapid() -> dict:
    publique, privee = generer_cles()
    return {
        "vapid_public_key": publique,
        "vapid_private_key": privee,
        "vapid_sujet": "mailto:test@example.org",
    }


def test_les_reglages_complets_donnent_l_adaptateur_vapid(cles_vapid):
    settings = Settings(_env_file=None, auth_mode="dev", **cles_vapid)

    assert isinstance(depuis_reglages(settings), PushWebPush)


def test_sans_cles_vapid_il_n_y_a_pas_de_push():
    assert depuis_reglages(Settings(_env_file=None, auth_mode="dev")) is None


def test_en_mode_demo_le_push_est_toujours_factice_meme_avec_des_cles(cles_vapid):
    settings = Settings(_env_file=None, auth_mode="demo", **cles_vapid)

    assert isinstance(depuis_reglages(settings), PushFactice)
