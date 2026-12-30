"""API de la vue Envoi (#63) : ce qu'il faut pour soumettre un Dossier « prête » depuis le
téléphone (lien de l'Offre, Source proposée, PDF), puis « Je l'ai envoyé ».

Le Dépôt emploi est le persona (adaptateur factice) ; les champs usuels, la lettre en texte et
les Réponses viennent de l'API du formulaire (`test_web_formulaire`).
"""

import datetime as dt
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.suivi.cache import inscrire, lire_candidature

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 6, 9, tzinfo=PARIS))
ATELIER = "Atelier-Quantique_2026-11-03"
"""« Prête » dans le persona ; son Offre est chez Lever, trouvée sur LinkedIn."""
PDF_CV = b"%PDF-1.5 cv"
PDF_LETTRE = b"%PDF-1.5 lettre"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def clone(tmp_path) -> Path:
    return tmp_path / "depot" / "clone"


@pytest.fixture
def client(engine, client_web, depot):
    client = client_web(depot=depot, horloge=HORLOGE)

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


def _envoi(client, dossier: str) -> dict:
    reponse = client.get(f"/api/candidatures/{dossier}/envoi")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def test_la_vue_envoi_donne_le_lien_de_l_offre_et_propose_la_source_ou_elle_a_ete_trouvee(
    client,
):
    envoi = _envoi(client, ATELIER)

    assert envoi["entreprise"] == "Atelier Quantique"
    assert envoi["intitule"] == "Ingénieur Machine Learning junior"
    assert envoi["etat"] == "prete"
    assert envoi["url"] == "https://jobs.eu.lever.co/atelier-quantique/0000-ingenieur-ml-junior"
    assert envoi["source_suggeree"] == "LinkedIn"


def _prete(depot, clone: Path, *, url: str | None = None) -> str:
    """Une Candidature « prête » chez Pixelia, ses PDF copiés dans son dossier."""
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Ingénieur ML", entreprise="Pixelia", url=url, source="LinkedIn"
            ),
            date=dt.date(2026, 12, 1),
        )
    )
    cv = depot.ecrire_variante_cv(
        dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche="Accroche."
    )
    lettre = depot.ecrire_lettre(dossier, macros={"motivation": "Motivation."})
    (clone / cv).with_suffix(".pdf").write_bytes(PDF_CV)
    (clone / lettre).with_suffix(".pdf").write_bytes(PDF_LETTRE)
    depot.marquer_prete(dossier, dt.date(2026, 12, 3))
    return dossier


def test_la_source_suggeree_est_celle_du_suivi_sans_la_deduire_du_lien(client, depot, clone):
    """La Source a été choisie à la création de la Candidature (#148) : une Candidature d'avant
    cette règle garde la sienne, même si son lien est celui d'un ATS."""
    dossier = _prete(depot, clone, url="https://boards.greenhouse.io/pixelia/jobs/4000001")

    assert _envoi(client, dossier)["source_suggeree"] == "LinkedIn"


def test_sans_dossier_en_base_champs_et_lettre_restent_et_les_questions_sont_expliquees(
    client, depot, clone
):
    dossier = _prete(depot, clone)

    envoi = _envoi(client, dossier)

    assert envoi["champs_usuels"]["email"] == "camille.martin@example.com"
    assert "Motivation." in envoi["lettre_en_texte"]
    assert "Dossier de candidature" in envoi["questions_indisponibles"]


def test_avec_son_dossier_en_base_les_questions_de_la_vue_envoi_sont_disponibles(
    client, depot, clone, engine, evaluer
):
    dossier = _prete(depot, clone)
    with Session(engine) as session, session.begin():
        inscrire_je_postule(
            session, dossier, offre_id=evaluer("Pixelia"), moment=HORLOGE.maintenant()
        )

    assert _envoi(client, dossier)["questions_indisponibles"] is None


def test_la_vue_envoi_nomme_l_offre_de_la_candidature_si_elle_est_en_base(
    client, depot, clone, engine, evaluer
):
    """L'ouvrir en fait l'Offre à laquelle rattacher la page de l'entreprise (#152)."""
    dossier = _prete(depot, clone)
    assert _envoi(client, dossier)["offre_id"] is None

    offre_id = evaluer("Pixelia")
    with Session(engine) as session, session.begin():
        inscrire(session, dossier, depot.suivi(dossier), offre_id=offre_id)

    assert _envoi(client, dossier)["offre_id"] == offre_id


def test_la_vue_envoi_donne_les_pdf_du_dossier_sous_les_noms_envoyes(client, depot, clone):
    dossier = _prete(depot, clone)

    assert _envoi(client, dossier)["pdfs"] == [
        {"document": "cv", "nom": "CV Camille Martin.pdf"},
        {"document": "lettre", "nom": "Lettre de motivation Camille Martin.pdf"},
    ]
    reponse = client.get(f"/api/candidatures/{dossier}/envoi/pdf/lettre")
    assert reponse.status_code == 200
    assert reponse.content == PDF_LETTRE
    assert reponse.headers["content-type"] == "application/pdf"
    assert reponse.headers["content-disposition"] == (
        'inline; filename="Lettre de motivation Camille Martin.pdf"; '
        "filename*=UTF-8''Lettre%20de%20motivation%20Camille%20Martin.pdf"
    )


def test_sans_pdf_dans_le_dossier_la_vue_envoi_n_en_propose_pas(client):
    assert _envoi(client, ATELIER)["pdfs"] == []
    assert client.get(f"/api/candidatures/{ATELIER}/envoi/pdf/cv").status_code == 404


def test_je_l_ai_envoye_note_l_envoi_dans_le_suivi_et_le_cache(client, depot, clone, engine):
    dossier = _prete(depot, clone)

    reponse = client.post(
        f"/api/candidatures/{dossier}/envoi", json={"source": "Welcome to the Jungle"}
    )

    assert reponse.status_code == 204, reponse.text
    suivi = depot.suivi(dossier)
    assert suivi.etat == "envoyee"
    assert suivi.envoi is not None
    assert (suivi.envoi.date, suivi.envoi.source) == (dt.date(2026, 12, 6), "Welcome to the Jungle")
    assert suivi.variante_cv == "cv_fr_pixelia.tex"
    with Session(engine) as session:
        candidature = lire_candidature(session, dossier)
    assert candidature is not None
    assert (candidature.etat, candidature.envoyee_le) == ("envoyee", dt.date(2026, 12, 6))


def test_je_l_ai_envoye_deux_fois_est_refuse(client, depot):
    assert (
        client.post(f"/api/candidatures/{ATELIER}/envoi", json={"source": "Lever"}).status_code
        == 204
    )

    reponse = client.post(f"/api/candidatures/{ATELIER}/envoi", json={"source": "Lever"})

    assert reponse.status_code == 409
    assert len([e for e in depot.suivi(ATELIER).evenements if e.type == "envoi"]) == 1


def test_je_l_ai_envoye_sans_source_est_refuse(client, depot):
    reponse = client.post(f"/api/candidatures/{ATELIER}/envoi", json={"source": "   "})

    assert reponse.status_code == 422
    assert depot.suivi(ATELIER).etat == "prete"
