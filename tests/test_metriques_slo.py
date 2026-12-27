"""`/metrics` de web : les mesures des SLO (#144) : fraîcheur des Offres, génération du Dossier,
Digests envoyés. La lecture des alertes est dans `test_metriques_lecture_alertes.py`."""

import json
import shutil
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.alertes.lecture import lire_alertes
from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.port import ALERTES
from assistant_emploi.messagerie.releve import relever
from assistant_emploi.notifications.models import DigestEnvoye
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.redaction.models import DossierEnBase

FIXTURES = Path(__file__).parent / "fixtures"
FRAICHEUR = "assistant_offre_fraicheur_seconds_bucket"
DOSSIER = "assistant_dossier_generation_seconds_bucket"
DIGESTS = "assistant_digests_envoyes_total"


@pytest.fixture
def horloge():
    return HorlogeReglable(datetime(2026, 12, 8, 9, 0, tzinfo=PARIS))


@pytest.fixture
def lire(engine_du_processus, client_web, horloge):
    """Lit `/metrics` comme Prometheus : {(échantillon, borne `le` en secondes): valeur}."""

    def _lire() -> dict[tuple[str, float | None], float]:
        reponse = client_web(horloge=horloge).get("/metrics")
        assert reponse.status_code == 200
        return {
            (e.name, float(e.labels["le"]) if "le" in e.labels else None): e.value
            for famille in text_string_to_metric_families(reponse.text)
            for e in famille.samples
        }

    return _lire


@pytest.fixture
def recevoir(engine_du_processus, horloge):
    """Reçoit un email d'alerte d'une seule Offre, puis le relève et le lit à l'heure de
    l'horloge ; renvoie les Offres mises en file."""
    boite = MessagerieFactice()

    def _recevoir(recu_le: datetime, reference: str = "IOS-2026-7001") -> list[int]:
        eml = (
            "From: jobs@careeralert.orange.com\r\nTo: candidat@example.com\r\nSubject: Alerte\r\n"
            f"Date: {format_datetime(recu_le)}\r\nMessage-ID: <{recu_le:%d%H%M}@example.com>\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            f"<a href='https://x.example.com/c'>Data Scientist {reference}</a>"
            f"<span class='js-job-id'>{reference}</span>"
            "<span class='js-job-location'>VILLEFICTIVE,FRANCE</span>\r\n"
        )
        boite.deposer(ALERTES, eml.encode())
        relever(boite, engine_du_processus, horloge)
        return lire_alertes(engine_du_processus, horloge)

    return _recevoir


@pytest.fixture
def evaluer(engine_du_processus, horloge):
    """Termine l'Adéquation d'une Offre à l'heure de l'horloge."""

    def _evaluer(offre_id: int, *, etape: str = "terminee") -> None:
        instant = horloge.maintenant().astimezone(UTC)
        with Session(engine_du_processus) as session, session.begin():
            session.add(
                Adequation(
                    offre_id=offre_id,
                    evaluee_le=instant,
                    terminee_le=instant if etape == "terminee" else None,
                    etape=etape,
                    version_prompt_pre_tri="v1",
                    modele_pre_tri="factice",
                    estimation=60,
                    champs={},
                    eliminations=[],
                    alerte_immediate=False,
                )
            )

    return _evaluer


def _visibles(metriques, borne_heures: float) -> tuple[float, float]:
    """(Offres visibles dans le délai, Offres comptées)."""
    return metriques[FRAICHEUR, borne_heures * 3600], metriques[FRAICHEUR, float("inf")]


def test_sans_offre_l_histogramme_est_a_zero_et_non_absent(lire):
    assert _visibles(lire(), 2) == (0, 0)


def test_le_delai_d_une_offre_d_alerte_part_de_la_premiere_releve_prevue(
    recevoir, evaluer, horloge, lire
):
    [offre] = recevoir(datetime(2026, 12, 8, 8, 52, tzinfo=PARIS))  # Relève prévue à 8 h 55
    horloge.regler(datetime(2026, 12, 8, 10, 50, tzinfo=PARIS))
    evaluer(offre)

    assert _visibles(lire(), 1) == (0, 1)  # 1 h 55
    assert _visibles(lire(), 2) == (1, 1)


def test_un_email_de_la_nuit_attend_la_releve_du_matin_sans_compter_comme_un_retard(
    recevoir, evaluer, horloge, lire
):
    [offre] = recevoir(datetime(2026, 12, 8, 2, 0, tzinfo=PARIS))
    horloge.regler(datetime(2026, 12, 8, 8, 0, tzinfo=PARIS))  # 1 h 55 après 6 h 05
    evaluer(offre)

    assert _visibles(lire(), 2) == (1, 1)


def test_une_releve_en_panne_compte_comme_un_retard(recevoir, evaluer, horloge, lire):
    """Reçu à 5 h 30, relevé à 9 h seulement : la Relève était prévue à 6 h 05."""
    [offre] = recevoir(datetime(2026, 12, 8, 5, 30, tzinfo=PARIS))
    evaluer(offre)

    assert _visibles(lire(), 2) == (0, 1)
    assert _visibles(lire(), 4) == (1, 1)


def test_une_offre_en_attente_compte_des_que_le_delai_est_depasse(recevoir, evaluer, horloge, lire):
    [offre] = recevoir(datetime(2026, 12, 8, 8, 52, tzinfo=PARIS))
    evaluer(offre, etape="pre_tri_fait")  # pas encore visible
    horloge.regler(datetime(2026, 12, 8, 10, 54, tzinfo=PARIS))
    assert _visibles(lire(), 2) == (0, 0)

    horloge.regler(datetime(2026, 12, 8, 10, 56, tzinfo=PARIS))
    assert _visibles(lire(), 24) == (0, 1)

    # Enfin visible : elle reste une seule Offre, toujours en retard.
    evaluer(offre)
    assert _visibles(lire(), 2) == (0, 1)
    assert _visibles(lire(), 4) == (1, 1)


def test_une_reevaluation_ne_change_pas_le_delai(recevoir, evaluer, horloge, lire):
    [offre] = recevoir(datetime(2026, 12, 8, 8, 52, tzinfo=PARIS))
    evaluer(offre)
    horloge.avancer(timedelta(days=3))
    evaluer(offre)

    assert _visibles(lire(), 2) == (1, 1)


def test_une_offre_ecartee_ou_ajoutee_a_la_main_ne_compte_pas(
    recevoir, evaluer, horloge, lire, engine_du_processus
):
    assert recevoir(datetime(2026, 11, 20, 9, 0, tzinfo=PARIS)) == []  # alerte trop ancienne
    with Session(engine_du_processus) as session, session.begin():
        a_la_main = enregistrer_offre(
            session,
            source="manuel",
            entreprise="Pixelia",
            titre="Ingénieur data",
            vue_le=horloge.maintenant(),
        ).offre.id
    evaluer(a_la_main)
    horloge.avancer(timedelta(days=1))

    assert _visibles(lire(), 2) == (0, 0)


def test_une_offre_ecartee_pour_son_age_puis_revue_compte_depuis_l_email_recent(
    recevoir, evaluer, horloge, lire
):
    recevoir(datetime(2026, 11, 20, 9, 0, tzinfo=PARIS))
    [offre] = recevoir(datetime(2026, 12, 8, 8, 52, tzinfo=PARIS))
    evaluer(offre)

    assert _visibles(lire(), 2) == (1, 1)


def test_le_delai_d_une_offre_du_polling_part_du_polling(
    engine_du_processus, tmp_path, evaluer, horloge, lire
):
    persona = shutil.copytree(FIXTURES / "persona", tmp_path / "persona")
    (persona / "entreprises_cibles.yaml").write_text(
        "- nom: Exemple Robotique\n"
        "  acces: {type: ats, ats: greenhouse, slug: exemple-robotique}\n"
        "  ajout: manuel\n",
        encoding="utf-8",
    )
    url = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs?content=true"
    board = json.loads((FIXTURES / "ats" / "greenhouse_board.json").read_text(encoding="utf-8"))
    depot = depot_factice(persona, tmp_path / "depot")
    # Au premier passage, les Offres anciennes d'un board sont écartées : il est vide.
    for contenu in ({"jobs": []}, board):
        horloge.avancer(timedelta(hours=2))
        client = ClientEnregistre({url: Reponse(200, contenu)})
        en_file = poller_entreprises_cibles(depot, engine_du_processus, client, horloge).en_file
    horloge.avancer(timedelta(minutes=50))
    for offre in en_file:
        evaluer(offre)

    assert len(en_file) == 2  # la troisième est hors de France
    assert _visibles(lire(), 0.5) == (0, 2)
    assert _visibles(lire(), 1) == (2, 2)


@pytest.fixture
def postuler(engine_du_processus, horloge):
    """« Je postule » à l'heure de l'horloge ; renvoie de quoi faire évoluer le Dossier."""

    def _postuler(dossier: str):
        with Session(engine_du_processus) as session, session.begin():
            offre = enregistrer_offre(
                session,
                source="manuel",
                entreprise=dossier,
                titre="Ingénieur data",
                vue_le=horloge.maintenant(),
            ).offre
            inscrire_je_postule(session, dossier, offre_id=offre.id, moment=horloge.maintenant())

        def _passer(statut: str) -> None:
            with Session(engine_du_processus) as session, session.begin():
                ligne = session.get_one(DossierEnBase, dossier)
                ligne.statut = statut
                if statut == "pret_a_relire":
                    ligne.pret_a_relire_le = horloge.maintenant().astimezone(UTC)

        return _passer

    return _postuler


def _prets(metriques, borne_minutes: float) -> tuple[float, float]:
    """(Dossiers prêts dans le délai, Dossiers comptés)."""
    return metriques[DOSSIER, borne_minutes * 60], metriques[DOSSIER, float("inf")]


def test_le_delai_d_un_dossier_va_de_je_postule_a_pret_a_relire(postuler, horloge, lire):
    assert _prets(lire(), 15) == (0, 0)
    rapide, lent = postuler("Pixelia_2026-12-08"), postuler("Cobaltix_2026-12-08")
    horloge.avancer(timedelta(minutes=4))
    rapide("pret_a_relire")
    assert _prets(lire(), 15) == (1, 1)  # le second est encore dans les temps

    horloge.avancer(timedelta(minutes=16))
    lent("pret_a_relire")

    metriques = lire()
    assert _prets(metriques, 2) == (0, 2)
    assert _prets(metriques, 5) == (1, 2)
    assert _prets(metriques, 15) == (1, 2)
    assert _prets(metriques, 30) == (2, 2)


def test_un_dossier_en_echec_compte_aussitot_et_un_dossier_bloque_apres_15_minutes(
    postuler, horloge, lire
):
    en_echec = postuler("Pixelia_2026-12-08")
    postuler("Cobaltix_2026-12-08")
    horloge.avancer(timedelta(minutes=3))
    en_echec("echec")
    assert _prets(lire(), 60) == (0, 1)

    horloge.avancer(timedelta(minutes=13))

    assert _prets(lire(), 60) == (0, 2)


def test_les_digests_envoyes_se_comptent(engine_du_processus, lire):
    assert lire()[DIGESTS, None] == 0
    with Session(engine_du_processus) as session, session.begin():
        for jour in (date(2026, 12, 7), date(2026, 12, 8)):
            envoye_le = datetime(jour.year, jour.month, jour.day, 7, tzinfo=UTC)
            session.add(DigestEnvoye(jour=jour, envoye_le=envoye_le, nb_offres=4, nb_appareils=1))

    assert lire()[DIGESTS, None] == 2
