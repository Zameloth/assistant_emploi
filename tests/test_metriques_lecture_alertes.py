"""`/metrics` de web : la lecture des alertes email, par Source (#140).

Les emails passent par la vraie Relève (boîte factice) et la vraie lecture des alertes.
"""

from datetime import datetime, timedelta
from email.utils import format_datetime
from itertools import count
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy.exc import OperationalError

from assistant_emploi.collecte.alertes import lecture
from assistant_emploi.collecte.alertes.lecteur import CartesLues
from assistant_emploi.collecte.alertes.lecture import (
    LECTEURS,
    Lecteur,
    lire_alertes,
    remettre_en_lecture,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.port import ALERTES
from assistant_emploi.messagerie.releve import relever

LUS = "assistant_alertes_emails_lus_total"
EN_ERREUR = "assistant_alertes_emails_en_erreur"
EN_ECHEC = "assistant_alertes_emails_en_echec_total"
OFFRES = "assistant_alertes_offres_vues_total"
IGNOREES = "assistant_alertes_cartes_ignorees_total"
SANS_LECTEUR = "assistant_alertes_emails_sans_lecteur"
DERNIER_EMAIL = "assistant_alertes_dernier_email_timestamp_seconds"
SILENCIEUSES = "assistant_alertes_sources_silencieuses"

ORANGE = "jobs@careeralert.orange.com"
LOREAL = "no-reply@tbjobalerts.com"
CREDIT_AGRICOLE = "groupecreditagricole@profils.org"
LINKEDIN = "jobalerts-noreply@linkedin.com"

FIXTURES = Path(__file__).parent / "fixtures" / "alertes"
MAINTENANT = datetime(2026, 12, 8, 9, 0, tzinfo=PARIS)


@pytest.fixture
def horloge():
    return HorlogeReglable(MAINTENANT)


@pytest.fixture
def recevoir(engine_du_processus, horloge):
    """Relève puis lit des emails d'alerte."""
    boite = MessagerieFactice()

    def _recevoir(*emails: bytes, lire: bool = True) -> None:
        for eml in emails:
            boite.deposer(ALERTES, eml)
        relever(boite, engine_du_processus, horloge)
        if lire:
            lire_alertes(engine_du_processus, horloge)

    return _recevoir


@pytest.fixture
def texte(engine_du_processus, horloge, client_web):
    def _texte() -> str:
        reponse = client_web(horloge=horloge).get("/metrics")
        assert reponse.status_code == 200
        return reponse.text

    return _texte


@pytest.fixture
def lire(texte):
    """Lit `/metrics` comme Prometheus : {(métrique, Source): valeur}."""

    def _lire() -> dict[tuple[str, str | None], float]:
        return {
            (e.name, e.labels.get("source")): e.value
            for famille in text_string_to_metric_families(texte())
            for e in famille.samples
        }

    return _lire


_numeros = count(1)


def _eml(expediteur: str, html: str = "<p>Rien.</p>", recu_le: datetime = MAINTENANT) -> bytes:
    return (
        f"From: {expediteur}\r\nTo: candidat@example.com\r\nSubject: Alerte\r\n"
        f"Date: {format_datetime(recu_le)}\r\nMessage-ID: <{next(_numeros)}@example.com>\r\n"
        f"Content-Type: text/html; charset=utf-8\r\n\r\n{html}\r\n"
    ).encode()


def _carte_orange(reference: str, titre: str = "Data Scientist F/H") -> str:
    return (
        f"<a href='https://x.example.com/c'>{titre}</a><span class='js-job-id'>{reference}</span>"
        "<span class='js-job-location'>VILLEFICTIVE,FRANCE</span>"
    )


def test_les_emails_lus_et_leurs_offres_se_comptent_par_source(recevoir, lire):
    recevoir(
        (FIXTURES / "linkedin" / "plus_de_30_offres.eml").read_bytes(),
        (FIXTURES / "linkedin" / "une_offre.eml").read_bytes(),
    )

    metriques = lire()

    assert metriques[LUS, "linkedin"] == 2
    assert metriques[OFFRES, "linkedin"] == 33
    assert metriques[EN_ERREUR, "linkedin"] == 0
    # Une Source qui n'a rien reçu est à zéro, et non absente.
    assert metriques[LUS, "wttj"] == metriques[OFFRES, "wttj"] == 0


def test_un_email_en_erreur_se_compte_jusqu_a_sa_remise_en_lecture(
    recevoir, lire, engine_du_processus, horloge
):
    recevoir(_eml(LINKEDIN))  # aucune carte : le gabarit a changé
    assert lire()[EN_ERREUR, "linkedin"] == 1

    remettre_en_lecture(engine_du_processus)

    assert lire()[EN_ERREUR, "linkedin"] == 0


def test_un_echec_de_lecture_reste_compte_une_seule_fois_apres_relecture(
    recevoir, lire, engine_du_processus, horloge
):
    """Le compteur du SLO : contrairement à `emails_en_erreur`, il ne redescend pas."""
    recevoir(_eml(ORANGE), _eml(LOREAL))
    assert lire()[EN_ECHEC, "grands_groupes"] == 2
    assert lire()[EN_ECHEC, "linkedin"] == 0

    remettre_en_lecture(engine_du_processus)
    assert lire()[EN_ECHEC, "grands_groupes"] == 2
    lire_alertes(engine_du_processus, horloge)  # toujours illisibles : les mêmes emails
    assert lire()[EN_ECHEC, "grands_groupes"] == 2

    remettre_en_lecture(engine_du_processus)
    corrige = Lecteur("orange", lambda alerte: CartesLues([]))
    lire_alertes(engine_du_processus, horloge, lecteurs={ORANGE: corrige, LOREAL: corrige})
    metriques = lire()
    assert metriques[LUS, "grands_groupes"] == 2
    assert metriques[EN_ERREUR, "grands_groupes"] == 0
    assert metriques[EN_ECHEC, "grands_groupes"] == 2


def test_un_echec_reste_compte_si_le_lecteur_est_retire(
    recevoir, lire, engine_du_processus, horloge
):
    """Un compteur qui baisse ferait recompter tous les échecs à Prometheus."""
    recevoir(_eml(LINKEDIN))
    remettre_en_lecture(engine_du_processus)
    lire_alertes(engine_du_processus, horloge, lecteurs={})

    metriques = lire()

    assert metriques[EN_ECHEC, "linkedin"] == 1
    assert metriques[EN_ERREUR, "linkedin"] == 0


def test_un_echec_de_source_retiree_est_aussi_sans_lecteur(
    recevoir, lire, engine_du_processus, horloge
):
    ancien = {"alertes@jobs.example.net": Lecteur("ancien", LECTEURS[ORANGE].lire)}
    recevoir(_eml("alertes@jobs.example.net"), lire=False)
    lire_alertes(engine_du_processus, horloge, lecteurs=ancien)
    remettre_en_lecture(engine_du_processus)
    lire_alertes(engine_du_processus, horloge)

    metriques = lire()

    assert metriques[EN_ECHEC, "grands_groupes"] == 1
    assert metriques[SANS_LECTEUR, None] == 1


def test_une_erreur_imprevue_se_compte_aussi_pour_la_source_de_l_expediteur(
    recevoir, lire, monkeypatch
):
    def base_perdue(*args):
        raise OperationalError("connexion perdue", None, Exception())

    # Hors du lecteur : le message est mis en erreur sans que sa Source soit notée.
    monkeypatch.setattr(lecture, "_enregistrer_les_offres", base_perdue)

    recevoir((FIXTURES / "linkedin" / "une_offre.eml").read_bytes())

    assert lire()[EN_ERREUR, "linkedin"] == lire()[EN_ECHEC, "linkedin"] == 1


def test_une_carte_ignoree_se_compte_alors_que_son_email_est_lu(recevoir, lire):
    recevoir(_eml(ORANGE, _carte_orange("IOS-2026-7001") + _carte_orange("illisible")))

    metriques = lire()

    assert metriques[LUS, "grands_groupes"] == 1
    assert metriques[OFFRES, "grands_groupes"] == 1
    assert metriques[IGNOREES, "grands_groupes"] == 1
    assert metriques[IGNOREES, "linkedin"] == 0


def test_un_email_sans_lecteur_se_compte_a_part_sauf_d_un_expediteur_sans_interet(recevoir, lire):
    recevoir(
        _eml("alertes@jobs.example.net"),
        _eml("Alertes@jobs.example.net"),
        _eml("DoNotReply@match.indeed.com"),
        _eml("no-reply@indeed.com"),
    )

    metriques = lire()

    assert metriques[SANS_LECTEUR, None] == 2
    assert all(valeur == 0 for (nom, _), valeur in metriques.items() if nom in (LUS, EN_ERREUR))


def test_un_ancien_email_dont_l_expediteur_a_desormais_un_lecteur_n_est_plus_sans_lecteur(
    recevoir, lire, engine_du_processus, horloge
):
    recevoir(_eml(LINKEDIN), lire=False)
    lire_alertes(engine_du_processus, horloge, lecteurs={})

    metriques = lire()

    assert metriques[SANS_LECTEUR, None] == 0
    assert metriques[DERNIER_EMAIL, "linkedin"] == MAINTENANT.timestamp()


def test_le_dernier_email_recu_date_une_source_meme_en_erreur_ou_pas_encore_lu(recevoir, lire):
    recevoir(
        _eml(LINKEDIN, recu_le=MAINTENANT - timedelta(days=4)),
        _eml(LINKEDIN, recu_le=MAINTENANT - timedelta(days=5)),
    )
    assert lire()[DERNIER_EMAIL, "linkedin"] == (MAINTENANT - timedelta(days=4)).timestamp()

    recevoir(_eml(LINKEDIN, recu_le=MAINTENANT - timedelta(hours=1)), lire=False)

    metriques = lire()
    assert metriques[DERNIER_EMAIL, "linkedin"] == (MAINTENANT - timedelta(hours=1)).timestamp()
    assert (DERNIER_EMAIL, "indeed") not in metriques  # jamais reçu : rien à dater


def test_un_grand_groupe_muet_se_compte_malgre_les_emails_des_autres(recevoir, lire, horloge):
    recevoir(_eml(ORANGE), _eml(LOREAL), _eml(CREDIT_AGRICOLE))
    horloge.avancer(timedelta(days=21))
    recevoir(_eml(ORANGE, recu_le=horloge.maintenant()))
    assert lire()[SILENCIEUSES, "grands_groupes"] == 0

    horloge.avancer(timedelta(minutes=1))

    metriques = lire()
    assert metriques[SILENCIEUSES, "grands_groupes"] == 2
    # Leur dernier email commun ne dirait rien d'un groupe muet : il n'est pas exposé.
    assert (DERNIER_EMAIL, "grands_groupes") not in metriques


def test_une_source_dont_le_lecteur_a_ete_retire_n_est_pas_silencieuse(
    recevoir, lire, engine_du_processus, horloge
):
    ancien = {"alertes@jobs.example.net": Lecteur("ancien", LECTEURS[ORANGE].lire)}
    recevoir(_eml("alertes@jobs.example.net", _carte_orange("IOS-2026-7001")), lire=False)
    lire_alertes(engine_du_processus, horloge, lecteurs=ancien)

    horloge.avancer(timedelta(days=30))

    assert lire()[SILENCIEUSES, "grands_groupes"] == 0


def test_ni_nom_d_entreprise_ni_adresse_dans_les_metriques(recevoir, texte):
    recevoir(*(_eml(expediteur) for expediteur in (*LECTEURS, "alertes@jobs.example.net")))

    exposees = texte().lower()

    generalistes = {"linkedin", "indeed", "hellowork", "francetravail", "wttj"}
    entreprises = {lecteur.source for lecteur in LECTEURS.values()} - generalistes
    assert entreprises == {"orange", "loreal", "credit_agricole", "thales", "totalenergies"}
    assert not [nom for nom in entreprises if nom in exposees]
    assert "@" not in exposees
    assert "example.net" not in exposees


def test_un_email_en_erreur_avant_le_choix_du_lecteur_n_est_pas_oublie(
    recevoir, lire, engine_du_processus, horloge
):
    class TableEnPanne(dict):
        def get(self, cle, defaut=None):
            raise RuntimeError("table des lecteurs illisible")

    recevoir(_eml("alertes@jobs.example.net"), lire=False)
    lire_alertes(engine_du_processus, horloge, lecteurs=TableEnPanne())

    assert lire()[SANS_LECTEUR, None] == 1
