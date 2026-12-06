"""La relève IMAP à sa couture : le port `Messagerie` (boîte factice) vers Postgres/SQLite."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.config import Settings
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.filtre import Filtre
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.messagerie.port import BOITE_DE_RECEPTION, MessagerieInjoignable
from assistant_emploi.messagerie.releve import relever

FIXTURES = Path(__file__).parent / "fixtures" / "messagerie"
INSTANT = datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)


@pytest.fixture
def horloge():
    return HorlogeReglable(INSTANT)


@pytest.fixture
def boite():
    return MessagerieFactice.depuis_fixtures(FIXTURES)


def _en_utc(instant: datetime) -> datetime:
    """SQLite ne conserve pas le fuseau : l'instant stocké est en UTC."""
    return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)


def _messages(engine, dossier: str | None = None) -> list[MessageReleve]:
    with Session(engine) as session:
        requete = select(MessageReleve).order_by(MessageReleve.id)
        if dossier:
            requete = requete.where(MessageReleve.dossier == dossier)
        return list(session.scalars(requete))


def test_la_releve_stocke_metadonnees_et_corps_des_messages_de_laboite_de_de_reception(
    engine, boite, horloge
):
    relever(boite, engine, horloge)

    accuse, proposition = _messages(engine, BOITE_DE_RECEPTION)
    assert accuse.message_id == "<accuse-001@brumeval.example.org>"
    assert accuse.expediteur == "recrutement@brumeval.example.org"
    assert accuse.destinataires == ["candidat@example.com"]
    assert accuse.objet == "Accusé de réception de votre candidature"
    assert _en_utc(accuse.recu_le) == datetime(2026, 11, 30, 8, 15, tzinfo=UTC)
    assert "bien reçu votre candidature" in accuse.corps
    assert proposition.objet == "Proposition d'entretien"


def _eml(expediteur: str, objet: str, message_id: str, dossier_destinataire="candidat@example.com"):
    return (
        f"From: {expediteur}\r\nTo: {dossier_destinataire}\r\nSubject: {objet}\r\n"
        f"Date: Wed, 02 Dec 2026 08:00:00 +0100\r\nMessage-ID: {message_id}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n\r\nCorps synthétique.\r\n"
    ).encode()


def test_la_releve_est_incrementale_et_idempotente(engine, boite, horloge):
    relever(boite, engine, horloge)
    avant = len(_messages(engine))

    relever(boite, engine, horloge)  # rien de nouveau : rien ne bouge
    assert len(_messages(engine)) == avant

    boite.deposer(
        BOITE_DE_RECEPTION, _eml("rh@cendrelune.example.org", "Retour", "<retour-1@cendrelune>")
    )
    relever(boite, engine, horloge)
    relever(boite, engine, horloge)

    nouveaux = _messages(engine)[avant:]
    assert [m.objet for m in nouveaux] == ["Retour"]
    assert nouveaux[0].uid == 3


def test_les_messages_des_alertes_et_des_envoyes_sont_stockes_avec_leur_statut(
    engine, boite, horloge
):
    relever(boite, engine, horloge)

    (alerte,) = _messages(engine, "Folders/Alertes")
    (envoye,) = _messages(engine, "Sent")
    assert alerte.statut == "en_attente_de_lecture"
    assert "Data Analyst chez Cendrelune" in alerte.corps
    assert envoye.statut == "envoye"
    assert envoye.expediteur == "candidat@example.com"
    assert {m.statut for m in _messages(engine, BOITE_DE_RECEPTION)} == {"a_traiter"}


def test_le_filtre_ecarte_les_pubs_proton_sans_conserver_leur_corps(engine, boite, horloge):
    boite.deposer(
        BOITE_DE_RECEPTION, _eml("Proton <news@mail.proton.me>", "Passez à Proton Plus", "<pub-1>")
    )

    relever(boite, engine, horloge)

    pub = _messages(engine, BOITE_DE_RECEPTION)[-1]
    assert (pub.statut, pub.motif_ecart, pub.corps) == ("ecarte", "expéditeur écarté", None)
    assert pub.objet == "Passez à Proton Plus"
    assert {m.statut for m in _messages(engine) if m.id != pub.id} <= {
        "a_traiter",
        "en_attente_de_lecture",
        "envoye",
    }


def test_un_recruteur_qui_ecrit_depuis_une_adresse_proton_personnelle_n_est_pas_ecarte(
    engine, boite, horloge
):
    boite.deposer(BOITE_DE_RECEPTION, _eml("rh@proton.me", "Votre candidature", "<rh-1>"))

    relever(boite, engine, horloge)

    assert _messages(engine, BOITE_DE_RECEPTION)[-1].statut == "a_traiter"


def test_les_expediteurs_connus_sans_interet_configures_sont_ecartes(engine, boite, horloge):
    boite.deposer(BOITE_DE_RECEPTION, _eml("promo@boutique.example.net", "Soldes", "<promo-1>"))
    boite.deposer(BOITE_DE_RECEPTION, _eml("rh@boutique.example.org", "Entretien", "<rh-2>"))

    relever(boite, engine, horloge, Filtre(expediteurs_ecartes=("boutique.example.net",)))

    promo, rh = _messages(engine, BOITE_DE_RECEPTION)[-2:]
    assert (promo.statut, rh.statut) == ("ecarte", "a_traiter")


def test_le_filtre_ne_touche_ni_aux_alertes_ni_aux_envoyes(engine, horloge):
    boite = MessagerieFactice()
    boite.deposer("Folders/Alertes", _eml("alertes@boutique.example.net", "Alerte", "<a-1>"))
    boite.deposer("Sent", _eml("candidat@example.com", "Re", "<s-1>", "promo@boutique.example.net"))

    relever(boite, engine, horloge, Filtre(expediteurs_ecartes=("boutique.example.net",)))

    assert {m.statut for m in _messages(engine)} == {"en_attente_de_lecture", "envoye"}


def test_bridge_injoignable_fait_echouer_la_releve_puis_elle_reprend_ou_elle_en_etait(
    engine, boite, horloge
):
    relever(boite, engine, horloge)
    avant = len(_messages(engine))
    boite.deposer(BOITE_DE_RECEPTION, _eml("rh@cendrelune.example.org", "Retour", "<retour-2>"))
    boite.couper()

    with pytest.raises(MessagerieInjoignable):
        relever(boite, engine, horloge)
    assert len(_messages(engine)) == avant

    boite.rallumer()
    relever(boite, engine, horloge)
    assert [m.objet for m in _messages(engine)[avant:]] == ["Retour"]


def test_un_dossier_renumerote_par_le_serveur_est_relu_sans_doublon(engine, boite, horloge):
    relever(boite, engine, horloge)
    avant = len(_messages(engine))

    # Nouvelle UIDVALIDITY : les UID repartent de 1 ; un message a disparu entre-temps.
    boite.renumeroter(BOITE_DE_RECEPTION, supprimer=1)
    boite.deposer(BOITE_DE_RECEPTION, _eml("rh@cendrelune.example.org", "Retour", "<retour-3>"))
    relever(boite, engine, horloge)
    relever(boite, engine, horloge)

    assert [m.objet for m in _messages(engine)[avant:]] == ["Retour"]


def test_uneboite_de_servie_par_petits_lots_est_relevee_en_entier_d_un_seul_passage(
    engine, horloge
):
    boite = MessagerieFactice.depuis_fixtures(FIXTURES)
    boite.limiter_les_lots(1)

    relever(boite, engine, horloge)

    assert [m.uid for m in _messages(engine, BOITE_DE_RECEPTION)] == [1, 2]
    assert len(_messages(engine)) == 4


def test_les_reglages_lisent_les_expediteurs_ecartes_separes_par_des_virgules(monkeypatch):
    monkeypatch.setenv(
        "MESSAGERIE_EXPEDITEURS_ECARTES", "promo@boutique.example.net, *.pub.example.org"
    )
    monkeypatch.setenv("BRIDGE_UTILISATEUR", "")

    reglages = Settings(_env_file=None)

    assert reglages.messagerie_expediteurs_ecartes == [
        "promo@boutique.example.net",
        "*.pub.example.org",
    ]
    assert reglages.bridge_utilisateur is None


def test_les_pubs_de_proton_publiees_par_proton_sont_ecartees_mais_pas_les_adresses_personnelles(
    engine, horloge
):
    boite = MessagerieFactice()
    for numero, expediteur in enumerate(
        [
            "Proton <contact@proton.me>",
            "Proton VPN <news@news.protonvpn.com>",
            "Proton VPN <offers@offer.protonvpn.com>",
            "Proton <no-reply@notify.proton.me>",
            "rh@proton.me",
            "rh@protonmail.com",
            "rh@mail.protonmail.com",
        ]
    ):
        boite.deposer(BOITE_DE_RECEPTION, _eml(expediteur, "Objet", f"<p-{numero}>"))

    relever(boite, engine, horloge)

    assert [m.statut for m in _messages(engine)] == [
        "ecarte",
        "ecarte",
        "ecarte",
        "ecarte",
        "a_traiter",
        "a_traiter",
        "a_traiter",
    ]
