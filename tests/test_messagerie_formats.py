"""La relève face aux messages réels : encodages, MIME, et mails mal formés qui ne doivent
jamais bloquer la Relève."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.messagerie.port import ALERTES, BOITE_DE_RECEPTION
from assistant_emploi.messagerie.releve import relever

FORMATS = Path(__file__).parent / "fixtures" / "messagerie_formats"
INSTANT = datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)


def _en_utc(instant: datetime) -> datetime:
    """SQLite ne conserve pas le fuseau : l'instant stocké est en UTC."""
    return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)


def _relever(engine, *noms: str, date_interne: datetime | None = None) -> list[MessageReleve]:
    boite = MessagerieFactice()
    for nom in noms:
        boite.deposer(BOITE_DE_RECEPTION, (FORMATS / f"{nom}.eml").read_bytes(), date_interne)
    relever(boite, engine, HorlogeReglable(INSTANT))
    with Session(engine) as session:
        return list(session.scalars(select(MessageReleve).order_by(MessageReleve.id)))


def test_les_mots_encodes_rfc_2047_sont_decodes_dans_l_objet_et_l_expediteur(engine):
    (message,) = _relever(engine, "rfc2047")

    assert message.objet == "Candidature à la poste réponse"
    assert message.expediteur == "rh@brumeval.example.org"


@pytest.mark.parametrize(
    ("nom", "attendu"),
    [
        ("latin1", "Réponse à votre candidature"),
        ("cp1252", "C’est l€ été"),
    ],
)
def test_le_corps_est_decode_selon_son_jeu_de_caracteres(engine, nom, attendu):
    (message,) = _relever(engine, nom)

    assert attendu in message.corps


def test_un_mail_html_seul_donne_un_texte_lisible_et_garde_son_html_avec_les_liens(engine):
    (message,) = _relever(engine, "html_seul")

    assert "Bonjour Théo" in message.corps
    assert "color:red" not in message.corps
    assert 'href="https://offres.example.net/1"' in message.corps_html


@pytest.mark.parametrize("nom", ["alternative", "imbrique_pj"])
def test_un_multipart_donne_le_texte_et_le_html_sans_la_piece_jointe(engine, nom):
    (message,) = _relever(engine, nom)

    assert message.corps == "texte brut"
    assert "<p>html" in message.corps_html


def test_le_html_des_alertes_est_garde_pour_leurs_liens_d_offres(engine):
    (message,) = _relever(engine, "alternative")

    assert "https://offres.example.net/2" in message.corps_html


def test_une_piece_jointe_texte_sans_autre_corps_tient_lieu_de_corps(engine):
    (message,) = _relever(engine, "pj_texte_seule")

    assert "contenu de la pièce jointe" in message.corps


def test_une_date_illisible_n_empeche_pas_le_stockage_et_prend_la_date_interne_imap(engine):
    interne = datetime(2026, 12, 3, 8, 30, tzinfo=UTC)

    (message,) = _relever(engine, "date_illisible", date_interne=interne)

    assert _en_utc(message.recu_le) == interne
    assert "date" in message.anomalie


def test_sans_date_interne_une_date_illisible_prend_l_instant_de_la_releve(engine):
    (message,) = _relever(engine, "date_illisible")

    assert _en_utc(message.recu_le) == INSTANT.astimezone(UTC)


def test_une_date_sans_fuseau_est_en_utc_quel_que_soit_le_fuseau_du_container(engine, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    import time

    time.tzset()
    try:
        (message,) = _relever(engine, "date_sans_fuseau")
    finally:
        monkeypatch.undo()
        time.tzset()

    assert _en_utc(message.recu_le) == datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def test_un_jeu_de_caracteres_inconnu_est_stocke_avec_une_anomalie(engine):
    (message,) = _relever(engine, "charset_inconnu")

    assert message.corps.strip() == "corps"
    assert "jeu de caractères" in message.anomalie


def test_les_octets_nuls_sont_retires_du_corps(engine):
    (message,) = _relever(engine, "octet_nul")

    assert message.corps.strip() == "avantapres"


def test_un_mail_mal_forme_ne_bloque_ni_les_suivants_ni_les_autres_dossiers(engine):
    boite = MessagerieFactice()
    boite.deposer(BOITE_DE_RECEPTION, (FORMATS / "date_illisible.eml").read_bytes())
    boite.deposer(BOITE_DE_RECEPTION, (FORMATS / "charset_inconnu.eml").read_bytes())
    boite.deposer(ALERTES, (FORMATS / "alternative.eml").read_bytes())

    relever(boite, engine, HorlogeReglable(INSTANT))
    relever(boite, engine, HorlogeReglable(INSTANT))

    with Session(engine) as session:
        messages = list(session.scalars(select(MessageReleve)))
    assert sorted(m.dossier for m in messages) == [ALERTES, BOITE_DE_RECEPTION, BOITE_DE_RECEPTION]


def test_un_message_sans_message_id_n_est_pas_restocke_apres_un_changement_d_uidvalidity(engine):
    boite = MessagerieFactice()
    boite.deposer(BOITE_DE_RECEPTION, (FORMATS / "sans_message_id.eml").read_bytes())
    boite.deposer(BOITE_DE_RECEPTION, (FORMATS / "rfc2047.eml").read_bytes())
    horloge = HorlogeReglable(INSTANT)
    relever(boite, engine, horloge)

    boite.renumeroter(BOITE_DE_RECEPTION)
    relever(boite, engine, horloge)

    with Session(engine) as session:
        assert len(list(session.scalars(select(MessageReleve)))) == 2
