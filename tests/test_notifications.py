"""Notifications Web Push : abonnements par appareil, envoi à tous, purge des abonnements expirés.

Le seam est le service `notifications` (abonner, envoyer à tous) devant le port `Push`, avec
l'adaptateur factice ; l'API HTTP et l'adaptateur réel ont leurs propres tests plus bas.
"""

from datetime import UTC, datetime

import pytest

from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.models import AbonnementPush
from assistant_emploi.notifications.port import Notification
from assistant_emploi.notifications.service import abonner, envoyer_a_tous

MAINTENANT = datetime(2026, 12, 3, 9, tzinfo=UTC)
NOTIFICATION = Notification(titre="Digest", corps="3 nouvelles Offres", url="/offres/12")


@pytest.fixture
def push() -> PushFactice:
    return PushFactice()


def test_une_notification_part_vers_tous_les_appareils_abonnes(session, push):
    abonner(
        session,
        endpoint="https://push.example/a",
        p256dh="pa",
        auth="aa",
        libelle="iPhone",
        maintenant=MAINTENANT,
    )
    abonner(
        session,
        endpoint="https://push.example/b",
        p256dh="pb",
        auth="ab",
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
            endpoint=f"https://push.example/{lettre}",
            p256dh="p",
            auth="a",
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
        endpoint="https://push.example/a",
        p256dh="p",
        auth="a",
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
        endpoint="https://push.example/a",
        p256dh="ancienne",
        auth="a",
        libelle="iPhone",
        maintenant=MAINTENANT,
    )
    second = abonner(
        session,
        endpoint="https://push.example/a",
        p256dh="nouvelle",
        auth="b",
        libelle="iPhone 15",
        maintenant=MAINTENANT,
    )
    session.commit()

    assert second.id == premier.id
    assert (second.p256dh, second.auth, second.libelle) == ("nouvelle", "b", "iPhone 15")
    assert compter(AbonnementPush) == 1
