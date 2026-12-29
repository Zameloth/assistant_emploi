"""Où l'on candidate (#148) : la Candidature, le Tri et « Je l'ai envoyé » prennent le lien et la
Source d'une seule Apparition de l'Offre, l'ATS ou le site de l'entreprise avant une Source
généraliste."""

import datetime as dt
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.candidatures import creer_candidature
from assistant_emploi.suivi.tri import lire_fiche

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"
JOUR = dt.date(2026, 12, 3)

LINKEDIN = ("linkedin", "https://www.linkedin.com/jobs/view/4000001")
INDEED = ("indeed", "https://fr.indeed.com/viewjob?jk=abc123")
GREENHOUSE = ("greenhouse", "https://boards.greenhouse.io/pixelia/jobs/4000001")
LEVER = ("lever", "https://jobs.lever.co/pixelia/11111111-2222-3333-4444-555555555555")
ORANGE = ("orange", "https://orange.jobs/fr/fr/job/IOS-2026-7001")
THALES = ("thales", "https://careers.thalesgroup.com/fr/fr/job/R0300001")
A_LA_MAIN = ("manuel", "https://example.com/pixelia/1")
MAL_FORMEE = "https://[pixelia/jobs/1"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def offre_vue(session):
    """Une Offre et ses Apparitions `(source, url)`, de la plus ancienne à la plus récente."""

    def _offre_vue(*apparitions: tuple[str, str | None]) -> int:
        vue_le = datetime(2026, 12, 1, tzinfo=UTC)
        offre = OffreCanonique(
            entreprise="Pixelia",
            titre="Ingénieur ML",
            ville="Paris",
            creee_le=vue_le,
            derniere_vue_le=vue_le,
        )
        session.add(offre)
        session.flush()
        for source, url in apparitions:
            session.add(Apparition(offre_id=offre.id, source=source, url=url, vue_le=vue_le))
            session.flush()
        session.commit()
        return offre.id

    return _offre_vue


@pytest.fixture
def candidater(session, depot):
    """« Je postule » : la Source et l'URL écrites dans `suivi.yaml`."""

    def _candidater(offre_id: int) -> tuple[str, str | None]:
        suivie = depot.suivi(creer_candidature(session, depot, offre_id, JOUR).dossier).offre
        return suivie.source, str(suivie.url) if suivie.url else None

    return _candidater


def test_une_offre_vue_sur_linkedin_puis_chez_un_ats_se_candidate_chez_l_ats(offre_vue, candidater):
    assert candidater(offre_vue(LINKEDIN, GREENHOUSE)) == GREENHOUSE


CAS = [
    pytest.param([LINKEDIN, ORANGE], ORANGE, id="site d'entreprise sans ATS reconnu"),
    pytest.param([ORANGE, LEVER], LEVER, id="l'ATS avant le site d'entreprise"),
    pytest.param([LEVER, GREENHOUSE], LEVER, id="deux ATS : le plus ancien"),
    pytest.param([LINKEDIN, THALES, ORANGE], THALES, id="deux sites : le plus ancien"),
    pytest.param([INDEED, LINKEDIN], INDEED, id="deux Sources généralistes : le plus ancien"),
    pytest.param(
        [LINKEDIN, A_LA_MAIN], LINKEDIN, id="la saisie à la main vaut une Source généraliste"
    ),
    pytest.param([A_LA_MAIN, LINKEDIN], A_LA_MAIN, id="la saisie à la main, plus ancienne"),
    pytest.param(
        [LINKEDIN, ("manuel", GREENHOUSE[1])],
        ("manuel", GREENHOUSE[1]),
        id="l'URL révèle l'ATS quelle que soit la Source",
    ),
    pytest.param([("indeed", None), LINKEDIN], LINKEDIN, id="première Apparition sans URL"),
    pytest.param([("orange", None), LINKEDIN], LINKEDIN, id="site d'entreprise sans URL"),
    pytest.param([("indeed", None), ("orange", None)], ("indeed", None), id="aucune URL"),
    pytest.param([], ("manuel", None), id="aucune Apparition"),
    pytest.param([("orange", MAL_FORMEE), LINKEDIN], LINKEDIN, id="une URL mal formée"),
    pytest.param(
        [LINKEDIN, ("lever", LEVER[1].removeprefix("https://"))],
        LEVER,
        id="une URL d'ATS collée sans schéma",
    ),
    pytest.param([("indeed", MAL_FORMEE)], ("indeed", None), id="seulement une URL mal formée"),
]


@pytest.mark.parametrize(("apparitions", "attendu"), CAS)
def test_l_url_et_la_source_viennent_de_la_meme_apparition(
    offre_vue, candidater, apparitions, attendu
):
    assert candidater(offre_vue(*apparitions)) == attendu


@pytest.mark.parametrize(("apparitions", "attendu"), CAS)
def test_le_tri_montre_le_lien_de_la_candidature(
    session, offre_vue, candidater, apparitions, attendu
):
    offre_id = offre_vue(*apparitions)

    fiche = lire_fiche(session, offre_id)

    assert fiche is not None
    assert fiche.offre.url == attendu[1] == candidater(offre_id)[1]


def test_candidater_chez_l_ats_ne_change_pas_les_apparitions(session, offre_vue, candidater):
    offre_id = offre_vue(LINKEDIN, GREENHOUSE)

    candidater(offre_id)

    offre = session.get_one(OffreCanonique, offre_id)
    assert [(a.source, a.url) for a in offre.apparitions] == [LINKEDIN, GREENHOUSE]


def test_je_l_ai_envoye_propose_la_source_de_l_ats_que_l_utilisateur_peut_changer(
    engine, client_web, depot, offre_vue, tmp_path
):
    client = client_web(
        depot=depot, horloge=HorlogeReglable(datetime(2026, 12, 6, 9, tzinfo=PARIS))
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    offre_id = offre_vue(LINKEDIN, GREENHOUSE)
    with Session(engine) as session, session.begin():
        dossier = creer_candidature(session, depot, offre_id, JOUR).dossier

    envoi = client.get(f"/api/candidatures/{dossier}/envoi").json()
    assert (envoi["source_suggeree"], envoi["url"]) == GREENHOUSE

    cv = depot.ecrire_variante_cv(
        dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche="Accroche."
    )
    lettre = depot.ecrire_lettre(dossier, macros={"motivation": "Motivation."})
    for brouillon in (cv, lettre):
        (tmp_path / "depot" / "clone" / brouillon).with_suffix(".pdf").write_bytes(b"%PDF-1.5")
    depot.marquer_prete(dossier, JOUR)
    reponse = client.post(f"/api/candidatures/{dossier}/envoi", json={"source": "linkedin"})
    assert reponse.status_code == 204, reponse.text
    assert depot.suivi(dossier).envoi.source == "linkedin"
