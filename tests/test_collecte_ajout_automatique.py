"""Ajout automatique d'une Entreprise cible : quand une Offre passe le Pré-tri et que son lien
révèle un ATS supporté, son entreprise rejoint `entreprises_cibles.yaml` par un commit du service
Dépôt, et le Digest suivant le dit en une ligne. Le retrait, lui, n'est jamais automatique.

Le seam est `ajouter_entreprise_de_l_offre` (et la section du Digest `lignes_du_digest`), sur le
Dépôt emploi factice, une base migrée, l'ATS en réponses enregistrées et l'horloge réglable.
"""

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.entreprises_cibles import (
    ajouter_entreprise_de_l_offre,
    lignes_du_digest,
    retirer_entreprise_de_l_offre,
)
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import AccesAts, EntrepriseCible
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.digest import SectionsDigest, envoyer_digest
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.service import abonner

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
LE_7_DECEMBRE = HorlogeReglable(datetime(2026, 12, 7, 11, 0, tzinfo=PARIS))
URL_ORME = "https://job-boards.greenhouse.io/ormeconseil/jobs/4012345678"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def distant(tmp_path) -> Path:
    return tmp_path / "depot" / "distant.git"


def _dernier_message(distant: Path) -> str:
    return subprocess.run(
        ["git", "log", "-1", "--format=%s", "main"],
        cwd=distant,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_l_entreprise_d_une_offre_qui_passe_le_pre_tri_devient_cible_avec_une_ligne_de_digest(
    engine, evaluer, depot, distant, session
):
    offre_id = evaluer("Orme Conseil", url=URL_ORME)

    ajoutee = ajouter_entreprise_de_l_offre(
        depot, engine, ClientEnregistre({}), offre_id, LE_7_DECEMBRE
    )

    attendue = EntrepriseCible(
        nom="Orme Conseil",
        acces=AccesAts(ats="greenhouse", slug="ormeconseil"),
        ajout="automatique",
    )
    assert ajoutee == attendue
    assert depot.entreprises_cibles()[-1] == attendue
    assert "Orme Conseil" in _dernier_message(distant)

    abonner(
        session,
        Destinataire("https://push.example/a", "pa", "aa"),
        libelle="iPhone",
        maintenant=datetime(2026, 12, 1, tzinfo=UTC),
    )
    push = PushFactice()
    sections = SectionsDigest()
    sections.ajouter(lignes_du_digest)
    envoyer_digest(session, push, horloge=LE_7_DECEMBRE, sections=sections)

    [envoi] = push.envoyees
    assert envoi.notification.corps.splitlines()[-1] == (
        "Nouvelle Entreprise cible : Orme Conseil (greenhouse)"
    )


def _tete(distant: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "main"], cwd=distant, check=True, capture_output=True, text=True
    ).stdout


@pytest.mark.parametrize(
    "options",
    [
        {"url": URL_ORME, "eliminee": True},  # écartée au Pré-tri
        {"url": URL_ORME, "evaluee": False},  # pas encore pré-triée
        {"url": "https://carrieres.example.com/orme/offres/12"},  # lien sans ATS supporté
        {"url": "https://orme.wd3.myworkdayjobs.com/fr-FR/Carrieres/job/Paris/Data_R123"},
    ],
    ids=["eliminee", "non-evaluee", "sans-ats", "workday"],
)
def test_rien_n_est_ajoute_sans_pre_tri_passe_ni_ats_supporte(
    engine, evaluer, session, depot, distant, options
):
    evaluee = options.pop("evaluee", True)
    if evaluee:
        offre_id = evaluer("Orme Conseil", **options)
    else:
        offre_id = enregistrer_offre(
            session,
            entreprise="Orme Conseil",
            titre="Ingénieur data",
            url=options["url"],
            vue_le=datetime(2026, 12, 1, tzinfo=UTC),
        ).offre.id
        session.commit()
    tete = _tete(distant)

    ajoutee = ajouter_entreprise_de_l_offre(
        depot, engine, ClientEnregistre({}), offre_id, LE_7_DECEMBRE
    )

    assert ajoutee is None
    assert _tete(distant) == tete
    assert lignes_du_digest(session, LE_7_DECEMBRE.aujourd_hui()) == []


def test_le_retrait_d_un_geste_est_commite_et_l_entreprise_n_est_plus_ajoutee_d_elle_meme(
    engine, evaluer, depot, distant
):
    offre_id = evaluer("Orme Conseil", url=URL_ORME)
    client = ClientEnregistre({})
    ajouter_entreprise_de_l_offre(depot, engine, client, offre_id, LE_7_DECEMBRE)

    assert retirer_entreprise_de_l_offre(depot, engine, offre_id, LE_7_DECEMBRE) is True

    assert "Orme Conseil" not in [e.nom for e in depot.entreprises_cibles()]
    assert "retrait de Orme Conseil" in _dernier_message(distant)
    tete = _tete(distant)
    autre = evaluer(
        "Orme Conseil", url="https://job-boards.greenhouse.io/ormeconseil/jobs/4099999999"
    )
    assert ajouter_entreprise_de_l_offre(depot, engine, client, autre, LE_7_DECEMBRE) is None
    assert _tete(distant) == tete


def test_retirer_l_entreprise_d_une_offre_sans_ats_ne_commite_rien(engine, evaluer, depot, distant):
    offre_id = evaluer("Orme Conseil")  # lien example.com
    tete = _tete(distant)

    assert retirer_entreprise_de_l_offre(depot, engine, offre_id, LE_7_DECEMBRE) is False
    assert _tete(distant) == tete


URL_SR = "https://jobs.smartrecruiters.com/ConseilExemple/602465370084639-charge-de-services-generaux-h-f"
# Le slug d'une clé ATS est en minuscules ; l'API de SmartRecruiters l'accepte ainsi.
SR_DETAIL = "https://api.smartrecruiters.com/v1/companies/conseilexemple/postings/602465370084639"


def _detail_sr() -> Reponse:
    chemin = RACINE / "tests" / "fixtures" / "ats" / "smartrecruiters_offre.json"
    return Reponse(200, json.loads(chemin.read_text(encoding="utf-8")))


def test_une_entreprise_smartrecruiters_n_est_ajoutee_qu_une_fois_son_identite_verifiee(
    engine, evaluer, depot
):
    offre_id = evaluer("Conseil Exemple SAS", url=URL_SR)
    client = ClientEnregistre({SR_DETAIL: _detail_sr()})

    ajoutee = ajouter_entreprise_de_l_offre(depot, engine, client, offre_id, LE_7_DECEMBRE)

    assert client.appels == [SR_DETAIL]
    assert ajoutee == EntrepriseCible(
        nom="Conseil Exemple",  # le nom que SmartRecruiters donne au compte
        acces=AccesAts(ats="smartrecruiters", slug="conseilexemple"),
        ajout="automatique",
    )
    assert depot.entreprises_cibles()[-1] == ajoutee


@pytest.mark.parametrize(
    ("entreprise", "detail"),
    [("Orme Conseil", _detail_sr()), ("Conseil Exemple", Reponse(404))],
    ids=["autre-entreprise", "offre-introuvable"],
)
def test_une_entreprise_smartrecruiters_a_l_identite_non_verifiee_n_est_pas_ajoutee(
    engine, evaluer, depot, distant, entreprise, detail
):
    offre_id = evaluer(entreprise, url=URL_SR)
    tete = _tete(distant)

    ajoutee = ajouter_entreprise_de_l_offre(
        depot, engine, ClientEnregistre({SR_DETAIL: detail}), offre_id, LE_7_DECEMBRE
    )

    assert ajoutee is None
    assert _tete(distant) == tete


def test_une_entreprise_lever_de_l_instance_ue_est_ajoutee_avec_son_instance(
    engine, evaluer, depot
):
    url = "https://jobs.eu.lever.co/cadence-exemple/60859b16-8331-5e0f-bf0f-e97a10da9c84"
    offre_id = evaluer("Cadence Exemple", url=url)

    ajoutee = ajouter_entreprise_de_l_offre(
        depot, engine, ClientEnregistre({}), offre_id, LE_7_DECEMBRE
    )

    assert ajoutee is not None
    assert ajoutee.acces == AccesAts(ats="lever", slug="cadence-exemple", instance="eu")


def test_le_digest_de_production_annonce_chaque_ajout_une_seule_fois(
    engine, evaluer, depot, session
):
    abonner(
        session,
        Destinataire("https://push.example/a", "pa", "aa"),
        libelle="iPhone",
        maintenant=datetime(2026, 12, 1, tzinfo=UTC),
    )
    session.commit()
    client = ClientEnregistre({})
    orme = evaluer("Orme Conseil", url=URL_ORME)
    ajouter_entreprise_de_l_offre(depot, engine, client, orme, LE_7_DECEMBRE)
    push = PushFactice()
    envoyer_digest(session, push, horloge=LE_7_DECEMBRE)  # sections de production
    session.commit()
    le_lendemain = HorlogeReglable(datetime(2026, 12, 8, 11, 0, tzinfo=PARIS))
    url = "https://jobs.eu.lever.co/cadence-exemple/60859b16-8331-5e0f-bf0f-e97a10da9c84"
    cadence = evaluer("Cadence Exemple", url=url)
    ajouter_entreprise_de_l_offre(depot, engine, client, cadence, le_lendemain)

    envoyer_digest(session, push, horloge=le_lendemain)

    premier, second = (e.notification.corps.splitlines() for e in push.envoyees)
    assert "Nouvelle Entreprise cible : Orme Conseil (greenhouse)" in premier
    assert [ligne for ligne in second if ligne.startswith("Nouvelle Entreprise cible")] == [
        "Nouvelle Entreprise cible : Cadence Exemple (lever)"
    ]
