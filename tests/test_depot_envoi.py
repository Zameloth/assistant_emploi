"""L'Envoi d'un Dossier « prête » (#63) dans le Dépôt emploi : « Je l'ai envoyé » passe la
Candidature à « envoyée » avec la date, la Source utilisée et la Variante CV ; la vue Envoi lit
les PDF copiés dans le dossier de la Candidature à « prête ».

Testés en direct (adaptateur factice) et à travers l'API HTTP interne (client HTTP réel). Les PDF
compilés sont simulés : la compilation a ses propres tests (`test_depot_brouillons`).
"""

import datetime as dt
import subprocess
from pathlib import Path

import pytest

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie
from assistant_emploi.depot.port import Depot, EcritureRefusee, NouvelleCandidature, PdfAJoindre

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
CREEE = dt.date(2026, 12, 1)
PRETE = dt.date(2026, 12, 3)
ENVOYEE = dt.date(2026, 12, 4)
PDF_CV = b"%PDF-1.5 cv"
PDF_LETTRE = b"%PDF-1.5 lettre"


@pytest.fixture(params=["factice", "http"])
def depot(request, tmp_path, client_depot_http) -> Depot:
    service = depot_factice(PERSONA, tmp_path / "depot")
    return service if request.param == "factice" else client_depot_http(service)


@pytest.fixture
def clone(tmp_path) -> Path:
    return tmp_path / "depot" / "clone"


@pytest.fixture
def distant(tmp_path) -> Path:
    return tmp_path / "depot" / "distant.git"


def _prete(depot: Depot, clone: Path, entreprise: str = "Pixelia") -> str:
    """Une Candidature « prête » : brouillons écrits, PDF posés comme compilés, « prête »."""
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise=entreprise, source="LinkedIn"),
            date=CREEE,
        )
    )
    cv = depot.ecrire_variante_cv(
        dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche="Accroche."
    )
    lettre = depot.ecrire_lettre(dossier, macros={"motivation": "Motivation."})
    (clone / cv).with_suffix(".pdf").write_bytes(PDF_CV)
    (clone / lettre).with_suffix(".pdf").write_bytes(PDF_LETTRE)
    depot.marquer_prete(dossier, PRETE)
    return dossier


def _dernier_commit(distant: Path) -> tuple[str, list[str]]:
    sortie = subprocess.run(
        ["git", "log", "-1", "--format=%s", "--name-only", "main"],
        cwd=distant,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\n")
    return sortie[0], [ligne for ligne in sortie[1:] if ligne]


def test_je_l_ai_envoye_note_la_date_la_source_et_la_variante_cv_en_un_commit(
    depot, clone, distant
):
    dossier = _prete(depot, clone)
    envoi = Envoi(date=ENVOYEE, source="Lever")

    depot.marquer_envoyee(dossier, envoi)

    suivi = depot.suivi(dossier)
    assert (suivi.etat, suivi.envoi) == ("envoyee", envoi)
    assert suivi.variante_cv == "cv_fr_pixelia.tex"
    # le changement d'état, comme toute transition, puis l'Envoi lui-même
    transition, envoye = suivi.evenements[-2:]
    assert (transition.date, transition.type, transition.vers) == (
        ENVOYEE,
        "changement_etat",
        "envoyee",
    )
    assert (envoye.date, envoye.type) == (ENVOYEE, "envoi")
    message, fichiers = _dernier_commit(distant)
    assert "envoyée" in message
    assert fichiers == [f"Candidatures/{dossier}/suivi.yaml"]


ATELIER = "Atelier-Quantique_2026-11-03"
"""Une Candidature « prête » du persona dont la Variante CV est nommée par le suivi, sans
Variante CV commitée à son nom."""


def test_sans_variante_cv_commitee_pour_elle_l_envoi_garde_celle_du_suivi(depot):
    depot.marquer_envoyee(ATELIER, Envoi(date=ENVOYEE, source="Lever"))

    assert depot.suivi(ATELIER).variante_cv == "cv_fr_ml.tex"


def test_je_l_ai_envoye_hors_de_prete_est_refuse_et_ne_change_rien(depot, distant):
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise="Pixelia", source="LinkedIn"),
            date=CREEE,
        )
    )
    tete = _dernier_commit(distant)

    with pytest.raises(EcritureRefusee, match="« en_preparation ».*« envoyee »"):
        depot.marquer_envoyee(dossier, Envoi(date=ENVOYEE, source="Lever"))

    assert depot.suivi(dossier).etat == "en_preparation"
    assert _dernier_commit(distant) == tete


def test_la_vue_envoi_lit_les_pdf_copies_a_prete_dans_le_dossier_de_la_candidature(depot, clone):
    dossier = _prete(depot, clone)

    assert depot.pdfs_du_dossier(dossier) == [
        PdfAJoindre(document="cv", nom="CV Camille Martin.pdf"),
        PdfAJoindre(document="lettre", nom="Lettre de motivation Camille Martin.pdf"),
    ]
    assert depot.pdf_du_dossier(dossier, "cv") == PDF_CV
    assert depot.pdf_du_dossier(dossier, "lettre") == PDF_LETTRE


def test_avant_prete_le_dossier_n_a_pas_de_pdf(depot):
    assert depot.pdfs_du_dossier(ATELIER) == []
    assert depot.pdf_du_dossier(ATELIER, "cv") is None


def test_les_pdf_restent_trouves_sous_leur_nom_si_le_nom_du_profil_change_apres_prete(
    depot, clone, tmp_path
):
    dossier = _prete(depot, clone)

    def renommer(racine: Path) -> None:
        profil = racine / "lettre_motivation" / "profil.tex"
        profil.write_text(profil.read_text().replace("{Camille Martin}", "{Camille Martin-Roux}"))

    _depuis_le_poste(tmp_path, renommer)
    depot.ajouter_evenement(dossier, Evenement(date=PRETE, type="note", note="tirée"))

    assert [pdf.nom for pdf in depot.pdfs_du_dossier(dossier)] == [
        "CV Camille Martin.pdf",
        "Lettre de motivation Camille Martin.pdf",
    ]
    assert depot.pdf_du_dossier(dossier, "cv") == PDF_CV


def test_le_suivi_yaml_ecrit_l_envoi_en_clair_sans_ancre_yaml(depot, clone):
    dossier = _prete(depot, clone)

    depot.marquer_envoyee(dossier, Envoi(date=ENVOYEE, source="Lever"))

    texte = (clone / "Candidatures" / dossier / "suivi.yaml").read_text(encoding="utf-8")
    assert "envoi:\n  date: 2026-12-04\n  source: Lever\n" in texte
    assert "  - date: 2026-12-04\n    type: envoi\n" in texte
    assert "&" not in texte and "*id" not in texte


def _depuis_le_poste(tmp_path: Path, modifier) -> None:
    """L'utilisateur modifie le Dépôt emploi depuis son poste et pousse : `modifier(racine)`."""
    poste = tmp_path / "poste"
    subprocess.run(
        ["git", "clone", "-q", str(tmp_path / "depot" / "distant.git"), str(poste)], check=True
    )
    modifier(poste)
    git = ["git", "-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-qam", "poste"], cwd=poste, check=True)
    subprocess.run(["git", "push", "-q"], cwd=poste, check=True)


def test_sans_aucune_variante_cv_connue_l_envoi_est_note_quand_meme(depot, tmp_path):
    def oublier_la_variante(racine: Path) -> None:
        suivi = racine / "Candidatures" / ATELIER / "suivi.yaml"
        suivi.write_text(suivi.read_text().replace("variante_cv: cv_fr_ml.tex\n", ""))

    _depuis_le_poste(tmp_path, oublier_la_variante)

    depot.marquer_envoyee(ATELIER, Envoi(date=ENVOYEE, source="LinkedIn"))

    suivi = depot.suivi(ATELIER)
    assert (suivi.etat, suivi.variante_cv) == ("envoyee", None)


def test_avec_plusieurs_variantes_cv_commitees_pour_elle_l_envoi_note_la_plus_recente(
    depot, clone, tmp_path
):
    dossier = _prete(depot, clone)

    def nouvelle_variante(racine: Path) -> None:
        source = (racine / "cv" / "cv_fr_pixelia.tex").read_text()
        (racine / "cv" / "cv_fr_pixelia_2.tex").write_text(source)
        subprocess.run(["git", "add", "cv/cv_fr_pixelia_2.tex"], cwd=racine, check=True)

    _depuis_le_poste(tmp_path, nouvelle_variante)

    depot.marquer_envoyee(dossier, Envoi(date=ENVOYEE, source="LinkedIn"))

    assert depot.suivi(dossier).variante_cv == "cv_fr_pixelia_2.tex"
