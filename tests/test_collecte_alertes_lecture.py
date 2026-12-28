"""La lecture des alertes à sa couture : les messages relevés de `Folders/Alertes` (boîte factice,
puis base SQLite) deviennent des Offres et des Apparitions, et leur statut de lecture est noté.

Le lecteur est choisi par l'expéditeur exact (`LECTEURS`) ; les tests qui simulent un lecteur en
panne ou un gabarit changé passent leur propre table.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.alertes.lecture import (
    LECTEURS,
    Lecteur,
    lire_alertes,
    remettre_en_lecture,
)
from assistant_emploi.collecte.alertes.liens import (
    LienIndisponible,
    LiensDeSuiviEnCache,
    LiensDeSuiviFactice,
)
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.exploitation.lecture_alertes import LectureSource, lectures_par_source
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.messagerie.port import ALERTES
from assistant_emploi.messagerie.releve import relever

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "linkedin"
FIXTURES_INDEED = Path(__file__).parent / "fixtures" / "alertes" / "indeed"
FIXTURES_HELLOWORK = FIXTURES.parent / "hellowork"
FIXTURES_FRANCETRAVAIL = FIXTURES.parent / "francetravail"
FIXTURES_WTTJ = FIXTURES.parent / "wttj"
INSTANT = datetime(2026, 12, 8, 9, 0, tzinfo=PARIS)


@pytest.fixture
def horloge():
    return HorlogeReglable(INSTANT)


@pytest.fixture
def boite():
    return MessagerieFactice()


def _en_utc(instant: datetime) -> datetime:
    return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)


def _relever(boite, engine, horloge, *emails: bytes, dossier: str = ALERTES) -> None:
    for eml in emails:
        boite.deposer(dossier, eml)
    relever(boite, engine, horloge)


def _fixture(nom: str) -> bytes:
    return (FIXTURES / nom).read_bytes()


def _messages(engine) -> list[MessageReleve]:
    with Session(engine) as session:
        return list(session.scalars(select(MessageReleve).order_by(MessageReleve.id)))


def _offres(engine) -> list[OffreCanonique]:
    with Session(engine) as session:
        return list(session.scalars(select(OffreCanonique).order_by(OffreCanonique.id)))


def _apparitions(engine) -> list[Apparition]:
    with Session(engine) as session:
        return list(session.scalars(select(Apparition).order_by(Apparition.id)))


def test_un_email_linkedin_releve_devient_une_offre_et_son_apparition_mise_en_file(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, _fixture("une_offre.eml"))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    (offre,) = _offres(engine)
    assert (offre.entreprise, offre.titre, offre.ville, offre.teletravail) == (
        "Lumen Analytics",
        "Data Scientist junior (H/F)",
        "Paris",
        "hybride",
    )
    (apparition,) = _apparitions(engine)
    assert apparition.source == "linkedin"
    assert apparition.cle_source == "linkedin:4000000001"
    assert _en_utc(apparition.vue_le) == datetime(2026, 12, 7, 8, 12, tzinfo=UTC)  # le message
    assert apparition.mentions == ["recrutement_actif", "candidature_simplifiee"]
    assert en_file == [offre.id]
    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture) == ("lu", "linkedin")
    assert (message.offres_vues, message.offres_nouvelles) == (1, 1)
    assert _en_utc(message.lu_le) == INSTANT.astimezone(UTC)


def _le_lendemain(eml: bytes) -> bytes:
    """Le même email d'alerte (LinkedIn ou Indeed), reçu le lendemain (autre Message-ID)."""
    return eml.replace(b"Mon, 07 Dec 2026 08:12", b"Tue, 08 Dec 2026 08:12").replace(
        b"-001@", b"-002@"
    )


def test_la_meme_offre_dans_deux_emails_successifs_donne_une_offre_et_deux_apparitions(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, _fixture("une_offre.eml"))
    lire_alertes(engine, horloge)
    _relever(boite, engine, horloge, _le_lendemain(_fixture("une_offre.eml")))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    (offre,) = _offres(engine)
    assert [a.offre_id for a in _apparitions(engine)] == [offre.id, offre.id]
    assert _en_utc(offre.derniere_vue_le) == datetime(2026, 12, 8, 8, 12, tzinfo=UTC)
    assert en_file == []  # déjà connue : pas de nouvelle Adéquation
    premier, second = _messages(engine)
    assert (second.statut, second.offres_vues, second.offres_nouvelles) == ("lu", 1, 0)
    assert premier.statut == "lu"


def _eml(expediteur: str, message_id: str, html: str = "<p>Rien à lire.</p>") -> bytes:
    return (
        f"From: {expediteur}\r\nTo: candidat@example.com\r\nSubject: Alerte\r\n"
        f"Date: Mon, 07 Dec 2026 08:00:00 +0100\r\nMessage-ID: {message_id}\r\n"
        f"Content-Type: text/html; charset=utf-8\r\n\r\n{html}\r\n"
    ).encode()


def test_un_expediteur_sans_lecteur_connu_ou_inconnu_laisse_son_message_sans_lecteur(
    engine, boite, horloge
):
    _relever(
        boite,
        engine,
        horloge,
        _eml("no-reply@indeed.com", "<reco-1@indeed.example.com>"),
        _eml("alertes@jobs.example.net", "<inconnu-1@jobs.example.net>"),
    )

    assert lire_alertes(engine, horloge) == []

    assert [(m.statut, m.source_lecture) for m in _messages(engine)] == [
        ("sans_lecteur", None),
        ("sans_lecteur", None),
    ]
    assert _offres(engine) == []


def _en_panne(message):
    raise ValueError("carte illisible")


def test_un_lecteur_qui_leve_laisse_son_message_en_erreur_sans_rien_enregistrer(
    engine, boite, horloge
):
    lecteurs = {**LECTEURS, "alertes@jobs.example.net": Lecteur("exemple", _en_panne)}
    _relever(
        boite,
        engine,
        horloge,
        _eml("alertes@jobs.example.net", "<panne-1@jobs.example.net>"),
        _fixture("une_offre.eml"),
    )

    lire_alertes(engine, horloge, lecteurs=lecteurs)

    en_panne, linkedin = _messages(engine)
    assert (en_panne.statut, en_panne.source_lecture) == ("en_erreur", "exemple")
    assert "carte illisible" in en_panne.erreur_lecture
    assert en_panne.offres_vues is None
    assert linkedin.statut == "lu"  # l'erreur n'arrête pas la lecture des suivants
    assert len(_offres(engine)) == 1


def test_zero_offre_d_un_expediteur_qui_a_un_lecteur_met_le_message_en_erreur(
    engine, boite, horloge
):
    # Un gabarit d'email changé : le lecteur LinkedIn ne reconnaît plus aucune carte.
    _relever(
        boite,
        engine,
        horloge,
        _eml("jobalerts-noreply@linkedin.com", "<gabarit-1@linkedin.example.com>"),
    )

    lire_alertes(engine, horloge)

    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture) == ("en_erreur", "linkedin")
    assert "aucune Offre" in message.erreur_lecture


def test_une_offre_nouvelle_clairement_hors_de_france_est_ecartee_sans_partir_en_adequation(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, _fixture("hors_france.eml"))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    londres, nantes = _offres(engine)
    assert londres.ecartee_du_pre_tri == "hors France"
    assert nantes.ecartee_du_pre_tri is None
    assert en_file == [nantes.id]


def _tirees(engine) -> list[OffreGolden]:
    with Session(engine) as session:
        return list(session.scalars(select(OffreGolden).where(OffreGolden.origine == "alerte")))


def test_les_offres_nouvelles_sont_tirees_pour_l_aveugle_avant_leur_mise_en_file(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, _fixture("plus_de_30_offres.eml"))
    tirees_a_la_mise_en_file: list[int] = []

    lire_alertes(
        engine,
        horloge,
        mettre_en_file=lambda ids: tirees_a_la_mise_en_file.append(len(_tirees(engine))),
    )

    tirees = _tirees(engine)
    # 32 Offres nouvelles : le tirage en retient plus de 3, plafonnées à 3 par Source et par jour.
    assert [(o.source, o.tiree_le_jour) for o in tirees] == [("linkedin", INSTANT.date())] * 3
    assert tirees_a_la_mise_en_file == [3]  # déjà tirées quand leur Adéquation part en file


def test_une_offre_deja_connue_n_est_jamais_tiree_pour_l_aveugle(engine, boite, horloge):
    vues_avant = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)
    with Session(engine) as session, session.begin():
        for k in range(32):  # les Offres de l'email, déjà collées à la main
            enregistrer_offre(
                session,
                vue_le=vues_avant,
                entreprise=f"Entreprise {k}",
                titre="Data Scientist",
                url=f"https://www.linkedin.com/jobs/view/{4000000100 + k}/",
            )
    _relever(boite, engine, horloge, _fixture("plus_de_30_offres.eml"))

    assert lire_alertes(engine, horloge) == []

    assert _tirees(engine) == []
    (message,) = _messages(engine)
    assert (message.offres_vues, message.offres_nouvelles) == (32, 0)


def test_apres_correction_les_messages_en_erreur_remis_en_lecture_sont_lus_sans_doublon(
    engine, boite, horloge
):
    lecteur_casse = {"jobalerts-noreply@linkedin.com": Lecteur("linkedin", _en_panne)}
    _relever(boite, engine, horloge, _fixture("une_offre.eml"))
    lire_alertes(engine, horloge, lecteurs=lecteur_casse)
    en_file: list[int] = []

    assert remettre_en_lecture(engine) == 1
    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)  # le lecteur corrigé
    assert remettre_en_lecture(engine) == 0  # une seconde remise en lecture ne trouve rien
    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    (message,) = _messages(engine)
    assert (message.statut, message.erreur_lecture) == ("lu", None)
    (offre,) = _offres(engine)
    assert len(_apparitions(engine)) == 1
    assert en_file == [offre.id]


def test_la_derniere_lecture_reussie_et_les_messages_en_erreur_se_lisent_par_source(
    engine, boite, horloge
):
    lecteurs = {**LECTEURS, "alertes@jobs.example.net": Lecteur("exemple", _en_panne)}
    _relever(boite, engine, horloge, _fixture("une_offre.eml"))
    lire_alertes(engine, horloge, lecteurs=lecteurs)
    horloge.avancer(timedelta(hours=1))
    _relever(boite, engine, horloge, _eml("alertes@jobs.example.net", "<panne-2@jobs.example.net>"))
    _relever(
        boite,
        engine,
        horloge,
        _eml("jobalerts-noreply@linkedin.com", "<vide@linkedin.example.com>"),
    )
    lire_alertes(engine, horloge, lecteurs=lecteurs)

    with Session(engine) as session:
        lectures = lectures_par_source(session)

    recu_le = datetime(2026, 12, 7, 7, 0, tzinfo=UTC)
    assert lectures == [
        LectureSource(
            "exemple",
            derniere_lecture_reussie_le=None,
            messages_en_erreur=1,
            messages_en_echec=1,
            dernier_email_recu_le=recu_le,
        ),
        LectureSource(
            "linkedin",
            derniere_lecture_reussie_le=INSTANT.astimezone(UTC),
            messages_lus=1,
            messages_en_erreur=1,
            messages_en_echec=1,
            offres_vues=1,
            dernier_email_recu_le=datetime(2026, 12, 7, 8, 12, tzinfo=UTC),
        ),
    ]


def test_un_message_sans_lecteur_est_remis_en_lecture_quand_son_expediteur_en_a_un(
    engine, boite, horloge
):
    # Des alertes reçues avant le lecteur de leur Source restent `sans_lecteur` ; une fois le
    # lecteur ajouté à la table, la remise en lecture les reprend, pas les autres.
    _relever(
        boite,
        engine,
        horloge,
        _eml("alertes@jobs.example.net", "<avant-1@jobs.example.net>"),
        _eml("inconnu@ailleurs.example.org", "<inconnu-2@ailleurs.example.org>"),
    )
    lire_alertes(engine, horloge)
    avec_lecteur = {**LECTEURS, "alertes@jobs.example.net": Lecteur("exemple", _en_panne)}

    assert remettre_en_lecture(engine, lecteurs=avec_lecteur) == 1

    assert [m.statut for m in _messages(engine)] == ["en_attente_de_lecture", "sans_lecteur"]


def test_une_offre_nouvelle_hors_de_france_n_est_jamais_tiree_pour_l_aveugle(
    engine, boite, horloge
):
    # Elle n'aura jamais d'Adéquation, donc n'irait jamais au Tri : tirée, elle occuperait une
    # place du golden set sans pouvoir être labellisée. Six Offres d'abord, pour que celle de
    # Londres reçoive l'identifiant 7, que le tirage retiendrait.
    with Session(engine) as session, session.begin():
        for k in range(6):
            enregistrer_offre(
                session, vue_le=INSTANT, entreprise=f"Entreprise {k}", titre="Data Scientist"
            )
    _relever(boite, engine, horloge, _fixture("hors_france.eml"))

    lire_alertes(engine, horloge)

    londres = _offres(engine)[6]
    assert (londres.id, londres.ecartee_du_pre_tri) == (7, "hors France")
    assert londres.id not in [o.offre_id for o in _tirees(engine)]


def test_les_offres_nouvelles_d_un_email_d_alerte_de_plus_de_7_jours_ne_partent_pas_en_adequation(
    engine, boite
):
    # Au premier déploiement, la Relève stocke tout l'historique de `Folders/Alertes` : comme au
    # premier passage du polling, les Offres anciennes sont enregistrées, pour être reconnues
    # ensuite, sans plus.
    horloge = HorlogeReglable(datetime(2026, 12, 15, 9, 0, tzinfo=PARIS))  # email du 7
    _relever(boite, engine, horloge, _fixture("une_offre.eml"))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    (offre,) = _offres(engine)
    assert offre.ecartee_du_pre_tri == "alerte de plus de 7 jours"
    assert en_file == []
    assert _tirees(engine) == []
    (message,) = _messages(engine)
    assert (message.statut, message.offres_nouvelles) == ("lu", 1)


def _recu_le(eml: bytes, date: bytes, message_id: bytes) -> bytes:
    """Le même email d'alerte, reçu à une autre date (autre Message-ID)."""
    for ancienne in (b"Mon, 07 Dec 2026 08:12", b"Tue, 08 Dec 2026 07:45"):
        eml = eml.replace(ancienne, date)
    for ancien in (b"<alerte-linkedin-001@", b"<alerte-linkedin-040@"):
        eml = eml.replace(ancien, message_id)
    return eml


def test_une_offre_d_un_vieil_email_revue_dans_un_email_recent_part_en_adequation(engine, boite):
    # Premier déploiement : l'historique (email du 7) puis l'email d'hier montrent la même Offre.
    # Six Offres d'abord, pour qu'elle reçoive l'identifiant 7, que le tirage retient.
    horloge = HorlogeReglable(datetime(2026, 12, 15, 9, 0, tzinfo=PARIS))
    with Session(engine) as session, session.begin():
        for k in range(6):
            enregistrer_offre(
                session, vue_le=INSTANT, entreprise=f"Entreprise {k}", titre="Data Scientist"
            )
    recent = _recu_le(_fixture("une_offre.eml"), b"Mon, 14 Dec 2026 08:12", b"<recent-1@")
    _relever(boite, engine, horloge, _fixture("une_offre.eml"), recent)
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    offre = _offres(engine)[6]
    assert (offre.id, offre.ecartee_du_pre_tri) == (7, None)
    assert en_file == [offre.id]
    assert [o.offre_id for o in _tirees(engine)] == [offre.id]


def test_une_offre_hors_france_reste_ecartee_quel_que_soit_l_age_de_l_email(engine, boite):
    horloge = HorlogeReglable(datetime(2026, 12, 16, 9, 0, tzinfo=PARIS))  # email du 8
    _relever(boite, engine, horloge, _fixture("hors_france.eml"))
    lire_alertes(engine, horloge)
    londres, nantes = _offres(engine)
    assert (londres.ecartee_du_pre_tri, nantes.ecartee_du_pre_tri) == (
        "hors France",  # le motif le plus fort
        "alerte de plus de 7 jours",
    )
    recent = _recu_le(_fixture("hors_france.eml"), b"Tue, 15 Dec 2026 07:45", b"<recent-2@")
    _relever(boite, engine, horloge, recent)
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    londres, nantes = _offres(engine)
    assert (londres.ecartee_du_pre_tri, nantes.ecartee_du_pre_tri) == ("hors France", None)
    assert en_file == [nantes.id]


def test_un_message_qu_une_autre_lecture_a_fini_pendant_le_lecteur_n_est_pas_ecrit_deux_fois(
    engine, boite, horloge
):
    # Le lecteur tourne hors transaction : une lecture concurrente peut finir le message pendant
    # ce temps. La seconde n'y écrit plus rien.
    def lecteur_double(message):
        with Session(engine) as session, session.begin():
            session.scalars(select(MessageReleve)).one().statut = "lu"
        return LECTEURS["jobalerts-noreply@linkedin.com"].lire(message)

    _relever(boite, engine, horloge, _fixture("une_offre.eml"))

    lire_alertes(
        engine,
        horloge,
        lecteurs={"jobalerts-noreply@linkedin.com": Lecteur("linkedin", lecteur_double)},
    )

    assert _offres(engine) == []
    (message,) = _messages(engine)
    assert (message.statut, message.lu_le, message.offres_vues) == ("lu", None, None)


class _TableEnPanne(dict):
    """Une table des lecteurs qui échoue sur un expéditeur : une erreur hors du lecteur."""

    def get(self, expediteur, defaut=None):
        if expediteur == "alertes@jobs.example.net":
            raise RuntimeError("panne inattendue")
        return super().get(expediteur, defaut)


def test_une_erreur_inattendue_sur_un_message_le_met_en_erreur_et_n_arrete_pas_les_suivants(
    engine, boite, horloge
):
    _relever(
        boite,
        engine,
        horloge,
        _eml("alertes@jobs.example.net", "<panne-3@jobs.example.net>"),
        _fixture("une_offre.eml"),
    )

    lire_alertes(engine, horloge, lecteurs=_TableEnPanne(LECTEURS))

    en_panne, linkedin = _messages(engine)
    assert en_panne.statut == "en_erreur"
    assert "panne inattendue" in en_panne.erreur_lecture
    assert linkedin.statut == "lu"


def test_un_email_indeed_releve_devient_ses_offres_non_sponsorisees_et_leurs_apparitions(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, (FIXTURES_INDEED / "plusieurs_offres.eml").read_bytes())
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    offres = _offres(engine)
    assert [o.titre for o in offres] == [
        "Ingénieur Machine Learning",
        "Data Engineer (H/F)",
        "Statisticien",
    ]
    assert [o.ville for o in offres] == ["Lyon", "Nantes", "Lille"]
    assert [(a.source, a.cle_source) for a in _apparitions(engine)] == [
        ("indeed", "indeed:a1b2c3d4e5f60101"),
        ("indeed", "indeed:a1b2c3d4e5f60102"),
        ("indeed", "indeed:a1b2c3d4e5f60103"),
    ]
    # L'ancienneté de l'email donne la date de publication (approximative) de l'Apparition.
    assert [a.publiee_le for a in _apparitions(engine)] == [
        date(2026, 12, 8),
        date(2026, 12, 7),
        date(2026, 11, 8),
    ]
    assert en_file == [o.id for o in offres]
    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture) == ("lu", "indeed")
    assert (message.offres_vues, message.offres_nouvelles) == (3, 3)


def test_le_meme_jk_dans_une_autre_alerte_indeed_est_une_apparition_sans_doublon(
    engine, boite, horloge
):
    une_offre = (FIXTURES_INDEED / "une_offre.eml").read_bytes()
    _relever(boite, engine, horloge, une_offre)
    lire_alertes(engine, horloge)
    # Même `jk`, mais titre et lieu changés : c'est le `jk` qui rapproche, pas la clé floue.
    _relever(
        boite,
        engine,
        horloge,
        _le_lendemain(une_offre)
        .replace(b"Data Scientist junior (H/F)", b"Scientifique des donn\xc3\xa9es")
        .replace(b"Paris (75)", b"Rennes (35)"),
    )
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    (offre,) = _offres(engine)
    assert [(a.offre_id, a.cle_source) for a in _apparitions(engine)] == [
        (offre.id, "indeed:a1b2c3d4e5f60001")
    ] * 2
    assert en_file == []
    # « il y a 3 jours » le 7, puis le 8 : l'Offre garde la plus ancienne date annoncée.
    assert [a.publiee_le for a in _apparitions(engine)] == [date(2026, 12, 4), date(2026, 12, 5)]
    with Session(engine) as session:
        assert session.get_one(OffreCanonique, offre.id).publiee_le == date(2026, 12, 4)


def test_les_recommandations_et_le_marketing_indeed_restent_sans_lecteur(engine, boite, horloge):
    _relever(
        boite,
        engine,
        horloge,
        _eml("donotreply@match.indeed.com", "<match-1@indeed.example.com>"),
        _eml("no-reply@indeed.com", "<marketing-1@indeed.example.com>"),
    )

    lire_alertes(engine, horloge)

    assert [(m.statut, m.source_lecture) for m in _messages(engine)] == [
        ("sans_lecteur", None),
        ("sans_lecteur", None),
    ]
    assert _offres(engine) == []


def test_un_email_indeed_de_seules_sponsorisees_est_lu_sans_offre(engine, boite, horloge):
    _relever(boite, engine, horloge, (FIXTURES_INDEED / "que_des_sponsorisees.eml").read_bytes())

    assert lire_alertes(engine, horloge) == []

    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture) == ("lu", "indeed")
    assert (message.offres_vues, message.offres_nouvelles) == (0, 0)
    assert _offres(engine) == []


def test_un_email_indeed_sans_aucune_carte_est_en_erreur(engine, boite, horloge):
    _relever(boite, engine, horloge, _eml("donotreply@jobalert.indeed.com", "<vide-1@indeed.x>"))

    lire_alertes(engine, horloge)

    (message,) = _messages(engine)
    assert message.statut == "en_erreur"
    assert "aucune Offre" in message.erreur_lecture


def _hellowork(nom: str, jour: int = 7, lot: str = "fixture") -> bytes:
    """Un email HelloWork synthétique, reçu le `jour` de décembre 2026 ; chaque email a ses propres
    liens de suivi (`lot`), même pour une Offre déjà vue. Dans `alerte.eml`, le lien de la première
    Offre se décode, ceux des deux autres non : ils passent par `LiensDeSuivi`."""
    eml = (FIXTURES_HELLOWORK / nom).read_bytes()
    return (
        eml.replace(b"Mon, 07 Dec 2026", f"{jour:02d} Dec 2026".encode())
        .replace(b"-hellowork-001@", f"-hellowork-{jour:03d}@".encode())
        .replace(b"/fixture", f"/{lot}".encode())
    )


def _lien(n: int, lot: str = "fixture") -> str:
    """Le lien de suivi, non décodable, de l'Offre `n` d'un email HelloWork synthétique."""
    return f"https://emails.hellowork.com/clic/{lot}{n:02d}a/{3 * n}/{lot}{n:02d}b/{lot}{n:02d}c"


def _offre_hellowork(identifiant: int) -> str:
    return f"https://www.hellowork.com/fr-fr/emplois/{identifiant}.html"


def test_une_alerte_hellowork_donne_des_offres_reconnues_par_l_id_hellowork(engine, boite, horloge):
    _relever(boite, engine, horloge, _hellowork("alerte.eml"))
    liens = LiensDeSuiviFactice({_lien(n): _offre_hellowork(7100000 + n) for n in (2, 3)})
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend, liens=liens)

    offres = _offres(engine)
    assert [(o.entreprise, o.titre, o.ville, o.contrat) for o in offres] == [
        ("Lumen Analytics", "Data Scientist H/F", "Paris", "cdi"),
        ("Vectorielle Santé", "Ingénieur Machine Learning H/F", "Neuilly-sur-Seine", "cdd"),
        ("Atelier Fictif", "Data Analyst Junior H/F", "Lyon", "cdi"),
    ]
    assert [(a.source, a.cle_source, a.url) for a in _apparitions(engine)] == [
        ("hellowork", f"hellowork:{7100000 + n}", _offre_hellowork(7100000 + n)) for n in (1, 2, 3)
    ]
    assert liens.appels == [_lien(2), _lien(3)]  # le lien décodé ne coûte aucune requête
    assert en_file == [o.id for o in offres]
    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture, message.offres_vues) == ("lu", "hellowork", 3)


def test_la_meme_offre_hellowork_deux_jours_de_suite_ne_donne_qu_une_offre_canonique(
    engine, boite, horloge
):
    # Chaque email a ses propres liens de suivi : seul l'ID HelloWork les relie.
    liens = LiensDeSuiviFactice(
        {_lien(n, lot): _offre_hellowork(7100000 + n) for n in (2, 3) for lot in ("lun", "mar")}
    )
    _relever(boite, engine, horloge, _hellowork("alerte.eml", jour=7, lot="lun"))
    lire_alertes(engine, horloge, liens=liens)
    _relever(boite, engine, horloge, _hellowork("alerte.eml", jour=8, lot="mar"))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend, liens=liens)

    assert len(_offres(engine)) == 3
    assert len(_apparitions(engine)) == 6
    assert en_file == []
    assert [m.offres_nouvelles for m in _messages(engine)] == [3, 0]


def test_un_lien_expire_ou_indisponible_n_empeche_rien_et_la_cle_floue_deduplique(
    engine, boite, horloge
):
    liens = LiensDeSuiviFactice(
        {_lien(n, "lun"): _offre_hellowork(7100000 + n) for n in (2, 3)}
        | {_lien(2, "mar"): None, _lien(3, "mar"): LienIndisponible("503")}  # expiré, en panne
    )
    _relever(boite, engine, horloge, _hellowork("alerte.eml", jour=7, lot="lun"))
    lire_alertes(engine, horloge, liens=liens)
    _relever(boite, engine, horloge, _hellowork("alerte.eml", jour=8, lot="mar"))

    lire_alertes(engine, horloge, liens=liens)

    assert len(_offres(engine)) == 3  # rattachées par l'entreprise, le titre et la ville
    mardi = _apparitions(engine)[3:]
    assert [a.url for a in mardi] == [_offre_hellowork(7100001), None, None]
    assert [m.statut for m in _messages(engine)] == ["lu", "lu"]


class _PlanteUneFois:
    """Des liens de suivi dont la résolution plante une fois sur un lien : le worker tué, une
    erreur imprévue au milieu d'un message."""

    def __init__(self, liens, lien_qui_plante: str) -> None:
        self._liens = liens
        self._lien_qui_plante: str | None = lien_qui_plante

    def resoudre(self, lien: str) -> str | None:
        if lien == self._lien_qui_plante:
            self._lien_qui_plante = None
            raise RuntimeError("worker interrompu")
        return self._liens.resoudre(lien)


def test_une_resolution_interrompue_ne_perd_rien_et_ne_redemande_que_les_liens_non_resolus(
    engine, boite, horloge
):
    factice = LiensDeSuiviFactice({_lien(n): _offre_hellowork(7100000 + n) for n in (2, 3)})
    liens = LiensDeSuiviEnCache(_PlanteUneFois(factice, _lien(3)), engine, horloge)
    _relever(boite, engine, horloge, _hellowork("alerte.eml"))

    lire_alertes(engine, horloge, liens=liens)

    (message,) = _messages(engine)
    assert message.statut == "en_erreur"
    assert _apparitions(engine) == []  # rien d'enregistré à moitié
    assert remettre_en_lecture(engine) == 1
    lire_alertes(engine, horloge, liens=liens)

    assert [a.cle_source for a in _apparitions(engine)] == [
        f"hellowork:{7100000 + n}" for n in (1, 2, 3)
    ]
    assert factice.appels == [_lien(2), _lien(3)]  # le lien 2, résolu, n'est pas redemandé


def test_le_salaire_affiche_par_l_email_est_garde_sur_l_apparition(engine, boite, horloge):
    _relever(boite, engine, horloge, _hellowork("recommandation.eml"))

    lire_alertes(engine, horloge, liens=LiensDeSuiviFactice({}))

    assert [a.salaire_affiche for a in _apparitions(engine)] == ["48 000 € / an", None]


class _LienCite:
    """Des liens de suivi dont la résolution échoue d'une erreur imprévue qui cite le lien."""

    def resoudre(self, lien: str) -> str | None:
        raise ValueError(f"lien illisible : {lien}")


def test_le_lien_de_suivi_n_est_jamais_ecrit_dans_l_erreur_ni_dans_le_journal(
    engine, boite, horloge, caplog
):
    _relever(boite, engine, horloge, _hellowork("alerte.eml"))

    lire_alertes(engine, horloge, liens=_LienCite())

    (message,) = _messages(engine)
    assert message.statut == "en_erreur"
    assert "emails.hellowork.com" in message.erreur_lecture  # l'hôte seul
    assert "/clic/" not in message.erreur_lecture
    assert "/clic/" not in caplog.text


def test_sans_liens_donnes_aucun_lien_de_suivi_ne_part_au_reseau_dans_les_tests(
    engine, boite, horloge, liens_de_suivi_sans_reseau
):
    _relever(boite, engine, horloge, _hellowork("alerte.eml"))

    lire_alertes(engine, horloge)

    assert liens_de_suivi_sans_reseau.appels == [_lien(2)]  # refusé par la table vide
    (message,) = _messages(engine)
    assert message.statut == "en_erreur"


def _francetravail(nom: str, jour: int = 7) -> bytes:
    """Un email France Travail synthétique, reçu le `jour` de décembre 2026 (autre Message-ID)."""
    eml = (FIXTURES_FRANCETRAVAIL / nom).read_bytes()
    return eml.replace(b"Mon, 07 Dec 2026", f"{jour:02d} Dec 2026".encode()).replace(
        b"-francetravail-001@", f"-francetravail-{jour:03d}@".encode()
    )


def test_une_alerte_france_travail_donne_des_offres_reconnues_par_l_id_france_travail(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, _francetravail("trois_offres.eml"))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    offres = _offres(engine)
    assert [(o.entreprise, o.titre, o.ville, o.contrat) for o in offres] == [
        ("Lumen Analytics", "Data Scientist H/F", "Paris", "cdi"),
        ("", "Ingénieur(e) Machine Learning (H/F)", "Neuilly-sur-Seine", "cdd"),  # sans entreprise
        ("Atelier Fictif & Associés", "Consultant Data - Mission freelance", "Paris", "freelance"),
    ]
    apparitions = _apparitions(engine)
    assert [(a.source, a.cle_source) for a in apparitions] == [
        ("francetravail", f"francetravail:{8100000 + n}") for n in (1, 2, 3)
    ]
    assert [a.salaire_affiche for a in apparitions] == [
        None,
        "Mensuel de 3500 Euros à 4200 Euros sur 12 mois",
        None,
    ]
    assert [a.publiee_le for a in apparitions] == [None, None, None]
    assert all(a.texte and a.texte.endswith("...") for a in apparitions)  # l'extrait, partiel
    assert all(a.texte_partiel for a in apparitions)
    assert en_file == [o.id for o in offres]
    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture, message.offres_vues) == (
        "lu",
        "francetravail",
        3,
    )


def test_la_meme_offre_france_travail_deux_jours_de_suite_ne_donne_qu_une_offre_canonique(
    engine, boite, horloge
):
    _relever(boite, engine, horloge, _francetravail("trois_offres.eml", jour=7))
    lire_alertes(engine, horloge)
    _relever(boite, engine, horloge, _francetravail("trois_offres.eml", jour=8))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    assert len(_offres(engine)) == 3
    assert len(_apparitions(engine)) == 6
    assert en_file == []
    assert [m.offres_nouvelles for m in _messages(engine)] == [3, 0]


def test_une_offre_france_travail_rejoint_la_meme_offre_vue_chez_hellowork_par_la_cle_floue(
    engine, boite, horloge
):
    liens = LiensDeSuiviFactice({_lien(n): _offre_hellowork(7100000 + n) for n in (2, 3)})
    _relever(boite, engine, horloge, _hellowork("alerte.eml"))
    lire_alertes(engine, horloge, liens=liens)
    _relever(boite, engine, horloge, _francetravail("trois_offres.eml"))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend, liens=liens)

    # « Lumen Analytics / Data Scientist H/F / Paris » : une Offre, deux Apparitions. Les deux
    # autres Offres France Travail sont nouvelles (l'une sans entreprise, que rien ne rapproche).
    assert len(_offres(engine)) == 5
    hellowork, france_travail, *_ = (a for a in _apparitions(engine) if a.offre_id == 1)
    assert (hellowork.source, france_travail.source) == ("hellowork", "francetravail")
    assert len(en_file) == 2


def test_une_offre_france_travail_a_l_etranger_est_ecartee_hors_france(engine, boite, horloge):
    eml = _francetravail("trois_offres.eml").replace(
        b"75 - Paris 15e Arrondissement", b"99 - Belgique"
    )
    _relever(boite, engine, horloge, eml)
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend)

    belge, *autres = _offres(engine)
    assert (belge.ville, belge.ecartee_du_pre_tri) == ("", "hors France")
    assert [o.ecartee_du_pre_tri for o in autres] == [None, None]
    assert en_file == [o.id for o in autres]


def test_deux_offres_france_travail_de_meme_entreprise_titre_et_ville_restent_deux_offres(
    engine, boite, horloge
):
    # La 3e carte reprend l'entreprise, le titre et la ville de la 1re : une autre annonce (autre
    # ID) au titre générique, que la clé floue ne doit pas absorber.
    eml = (
        _francetravail("trois_offres.eml")
        .replace(b"Consultant Data - Mission freelance", b"Data Scientist H/F")
        .replace("Atelier Fictif &amp; Associés".encode(), b"Lumen Analytics")
    )
    _relever(boite, engine, horloge, eml)

    lire_alertes(engine, horloge)

    assert [o.titre for o in _offres(engine)].count("Data Scientist H/F") == 2
    assert len(_offres(engine)) == 3


def test_deux_offres_hellowork_de_meme_entreprise_titre_et_ville_restent_deux_offres(
    engine, boite, horloge
):
    eml = (
        _hellowork("alerte.eml")
        .replace(b"Data Analyst Junior H/F", b"Data Scientist H/F")
        .replace(b"Atelier Fictif", b"Lumen Analytics")
        .replace(b"Lyon 3e - 69", b"Paris 15e - 75")
    )
    liens = LiensDeSuiviFactice({_lien(n): _offre_hellowork(7100000 + n) for n in (2, 3)})
    _relever(boite, engine, horloge, eml)

    lire_alertes(engine, horloge, liens=liens)

    assert [(o.entreprise, o.titre, o.ville) for o in _offres(engine)].count(
        ("Lumen Analytics", "Data Scientist H/F", "Paris")
    ) == 2
    assert len(_offres(engine)) == 3


def test_une_carte_hellowork_sans_entreprise_met_toujours_le_message_en_erreur(
    engine, boite, horloge
):
    eml = _hellowork("alerte.eml").replace(b"Atelier Fictif", b"")
    liens = LiensDeSuiviFactice({_lien(n): _offre_hellowork(7100000 + n) for n in (2, 3)})
    _relever(boite, engine, horloge, eml)

    lire_alertes(engine, horloge, liens=liens)

    (message,) = _messages(engine)
    assert message.statut == "en_erreur"
    assert "entreprise" in message.erreur_lecture
    assert _offres(engine) == []


FIXTURES_GRANDS_GROUPES = {
    "orange": FIXTURES.parent / "orange" / "alerte.eml",
    "credit_agricole": FIXTURES.parent / "credit_agricole" / "alerte.eml",
    "loreal": FIXTURES.parent / "loreal" / "alerte.eml",
}


def test_les_alertes_des_grands_groupes_donnent_des_offres_reconnues_par_leur_cle_de_source(
    engine, boite, horloge
):
    for chemin in FIXTURES_GRANDS_GROUPES.values():
        boite.deposer(ALERTES, chemin.read_bytes())
    relever(boite, engine, horloge)

    lire_alertes(engine, horloge, liens=LiensDeSuiviFactice({}))

    assert sorted((a.source, a.cle_source) for a in _apparitions(engine)) == [
        ("credit_agricole", "credit_agricole:2026-900001"),
        ("credit_agricole", "credit_agricole:2026-900002"),
        ("loreal", "loreal:90000000001"),
        ("loreal", "loreal:90000000002"),
        ("orange", "orange:IOS-2026-9001"),
        ("orange", "orange:IOS-2026-9002"),
        ("orange", "orange:IOS-2026-9003"),
    ]
    assert {m.statut for m in _messages(engine)} == {"lu"}
    texte = {a.cle_source: a.texte for a in _apparitions(engine)}
    assert texte["credit_agricole:2026-900001"].startswith("À propos de l'équipe Data")
    assert texte["orange:IOS-2026-9001"] is None
    partiel = {a.cle_source: a.texte_partiel for a in _apparitions(engine)}
    assert partiel["credit_agricole:2026-900001"] is True
    assert partiel["loreal:90000000001"] is False
    # Les villes : l'arrondissement d'Orange donne Paris ; « France » (Crédit Agricole) aucune.
    with Session(engine) as session:
        villes = {
            a.cle_source: session.get_one(OffreCanonique, a.offre_id).ville
            for a in _apparitions(engine)
        }
    assert villes["orange:IOS-2026-9003"] == "PARIS"
    assert villes["credit_agricole:2026-900001"] == ""
    assert villes["loreal:90000000001"] == "Ville-Fictive"


def _thales(jour: int) -> bytes:
    """L'email Thales synthétique à 5 Offres, reçu le `jour` de décembre 2026 : ses liens de suivi
    changent d'un email à l'autre, pas ses Offres."""
    eml = (FIXTURES.parent / "thales" / "alerte.eml").read_bytes()
    return (
        eml.replace(b"Thu, 24 Dec 2026", f"{jour:02d} Dec 2026".encode())
        .replace(b"-thales-001@", f"-thales-{jour:03d}@".encode())
        .replace(b"upn=fixture", f"upn=j{jour:02d}fixture".encode())
    )


def _resolutions_thales(jour: int) -> dict[str, str | LienIndisponible | None]:
    return {
        f"https://u00000000.ct.sendgrid.example.com/ls/click?upn=j{jour:02d}fixture{n:02d}": (
            f"https://careers.thalesgroup.com/fr/fr/job/R090000{n}/offre-{n}"
        )
        for n in range(1, 6)
    }


def test_les_memes_offres_thales_dans_deux_emails_ne_sont_pas_dupliquees(engine, boite, horloge):
    _relever(boite, engine, horloge, _thales(7), _thales(8))
    liens = LiensDeSuiviFactice(_resolutions_thales(7) | _resolutions_thales(8))
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend, liens=liens)

    # Deux Offres de même titre et de même ville restent distinctes : leur référence diffère.
    offres = _offres(engine)
    assert [(o.entreprise, o.titre, o.ville) for o in offres] == [
        ("Thales", "Data Scientist F/H", "Ville-Fictive"),
        ("Thales", "Ingénieur IA & Machine Learning F/H", "Bourg-Exemple"),
        ("Thales", "Ingénieur Vision par ordinateur F/H", "Paris"),
        ("Thales", "Chercheur en apprentissage automatique F/H", "Ville-Fictive"),
        ("Thales", "Data Scientist F/H", "Ville-Fictive"),
    ]
    assert en_file == [o.id for o in offres]
    assert [(a.source, a.cle_source) for a in _apparitions(engine)] == [
        ("thales", f"thales:R090000{n}") for n in range(1, 6)
    ] * 2
    # Seuls les liens des titres sont suivis : ni « Postuler », ni le pied d'email.
    assert liens.appels == [*_resolutions_thales(7), *_resolutions_thales(8)]
    assert [(m.statut, m.source_lecture, m.offres_nouvelles) for m in _messages(engine)] == [
        ("lu", "thales", 5),
        ("lu", "thales", 0),
    ]


def test_une_alerte_totalenergies_ne_suit_que_ses_liens_d_offre_et_ne_garde_aucun_jeton(
    engine, boite, horloge, caplog
):
    caplog.set_level("INFO")
    dossier = FIXTURES.parent / "totalenergies"
    _relever(
        boite,
        engine,
        horloge,
        (dossier / "une_offre.eml").read_bytes(),
        (dossier / "plusieurs_offres.eml").read_bytes(),
    )
    suivi = "https://tracking.mailing.totalenergies.example.com/lnk/fixture0"
    offre = "https://jobs.totalenergies.com/fr_FR/careers/JobDetail/Offre/9000"
    # Tout autre lien (liste complète, modification de l'alerte, désabonnement) ferait échouer.
    liens = LiensDeSuiviFactice({f"{suivi}{n}": f"{offre}{n}?uid=fictif" for n in range(1, 4)})
    en_file: list[int] = []

    lire_alertes(engine, horloge, mettre_en_file=en_file.extend, liens=liens)

    assert liens.appels == [f"{suivi}{n}" for n in (1, 1, 2, 3)]
    offres = _offres(engine)
    assert [(o.entreprise, o.titre, o.ville) for o in offres] == [
        ("TotalEnergies", "Data Scientist H/F", ""),
        ("TotalEnergies", "Ingénieur IA & Machine Learning - Débutant H/F", ""),
        ("TotalEnergies", "STAGE - Vision par ordinateur H/F", ""),
    ]
    assert en_file == [o.id for o in offres]
    # La première Offre, vue dans les deux emails, n'est pas dupliquée.
    assert [(a.source, a.cle_source, a.url) for a in _apparitions(engine)] == [
        ("totalenergies", f"totalenergies:9000{n}", f"{offre}{n}") for n in (1, 1, 2, 3)
    ]
    assert [(m.statut, m.source_lecture, m.offres_nouvelles) for m in _messages(engine)] == [
        ("lu", "totalenergies", 1),
        ("lu", "totalenergies", 2),
    ]
    assert "uid" not in caplog.text and "/lnk/" not in caplog.text


def _wttj(jour: int = 7) -> bytes:
    """Un email WTTJ synthétique à 4 Offres, reçu le `jour` de décembre 2026 (autre Message-ID)."""
    eml = (FIXTURES_WTTJ / "alerte.eml").read_bytes()
    return eml.replace(b"Mon, 07 Dec 2026", f"{jour:02d} Dec 2026".encode()).replace(
        b"-wttj-001@", f"-wttj-{jour:03d}@".encode()
    )


def _lien_wttj(n: int) -> str:
    return f"https://t.welcometothejungle.com/ls/click?upn=u001.fixture{n:02d}c"


def _offre_wttj(entreprise: str, slug: str) -> str:
    return f"https://www.welcometothejungle.com/fr/companies/{entreprise}/jobs/{slug}"


_RESOLUTIONS_WTTJ = {
    _lien_wttj(1): _offre_wttj("lumen-analytics", "data-scientist_paris"),
    _lien_wttj(2): _offre_wttj("atelier-fictif", "ingenieur-ml_lyon"),
    _lien_wttj(3): _offre_wttj("vectorielle-sante", "stage-data-analyst_neuilly"),
    _lien_wttj(4): _offre_wttj("nuage-imaginaire", "product-designer"),
}


def test_une_alerte_wttj_donne_des_offres_reconnues_par_la_cle_wttj(engine, boite, horloge):
    _relever(boite, engine, horloge, _wttj())
    liens = LiensDeSuiviFactice(_RESOLUTIONS_WTTJ)

    lire_alertes(engine, horloge, liens=liens)

    assert [(o.entreprise, o.titre, o.ville, o.contrat) for o in _offres(engine)] == [
        ("Lumen Analytics", "Data Scientist H/F", "Paris", "cdi"),
        ("Atelier Fictif & Associés", "Ingénieur Machine Learning", "Lyon", "cdd"),
        ("Vectorielle Santé", "Stage Data Analyst", "Neuilly-sur-Seine", "stage"),
        ("Nuage Imaginaire", "Product Designer", "", "freelance"),
    ]
    assert [(a.source, a.cle_source, a.publiee_le) for a in _apparitions(engine)] == [
        ("wttj", "wttj:lumen-analytics/data-scientist_paris", None),
        ("wttj", "wttj:atelier-fictif/ingenieur-ml_lyon", None),
        ("wttj", "wttj:vectorielle-sante/stage-data-analyst_neuilly", None),
        ("wttj", "wttj:nuage-imaginaire/product-designer", None),
    ]
    assert liens.appels == [_lien_wttj(n) for n in (1, 2, 3, 4)]
    (message,) = _messages(engine)
    assert (message.statut, message.source_lecture, message.offres_vues) == ("lu", "wttj", 4)


def test_une_offre_wttj_rejoint_l_offre_canonique_du_polling_par_la_cle_floue(
    engine, boite, horloge
):
    with Session(engine) as session, session.begin():
        enregistrer_offre(
            session,
            vue_le=INSTANT,
            source="greenhouse",
            entreprise="Lumen Analytics",
            titre="Data Scientist H/F",
            ville="Paris",
            url="https://boards.greenhouse.io/lumen/jobs/4012345006",
        )
    _relever(boite, engine, horloge, _wttj())
    en_file: list[int] = []

    lire_alertes(
        engine, horloge, mettre_en_file=en_file.extend, liens=LiensDeSuiviFactice(_RESOLUTIONS_WTTJ)
    )

    assert len(_offres(engine)) == 4  # celle du polling, plus les trois autres de l'email
    polling, wttj, *_ = (a for a in _apparitions(engine) if a.offre_id == 1)
    assert (polling.source, wttj.source) == ("greenhouse", "wttj")
    assert len(en_file) == 3  # l'Offre déjà connue n'est pas réévaluée


def test_le_lien_de_suivi_wttj_n_est_jamais_ecrit_dans_l_erreur_ni_dans_le_journal(
    engine, boite, horloge, caplog
):
    _relever(boite, engine, horloge, _wttj())

    lire_alertes(engine, horloge, liens=_LienCite())

    (message,) = _messages(engine)
    assert message.statut == "en_erreur"
    assert "t.welcometothejungle.com" in message.erreur_lecture  # l'hôte seul
    assert "upn" not in message.erreur_lecture
    assert "upn" not in caplog.text
