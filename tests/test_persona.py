"""Le Dépôt emploi factice du persona inventé « Camille Martin » (ADR 0004)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from assistant_emploi.depot.fichiers import (
    load_attentes,
    load_entreprises_cibles,
    load_golden_set,
    load_suivi,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


def test_les_fichiers_du_persona_respectent_leurs_schemas():
    load_attentes(PERSONA / "attentes.yaml")
    assert load_entreprises_cibles(PERSONA / "entreprises_cibles.yaml")
    suivis = sorted((PERSONA / "Candidatures").glob("*/suivi.yaml"))
    assert len(suivis) == 2
    for suivi in suivis:
        load_suivi(suivi)
    assert load_golden_set(PERSONA / "evaluation" / "golden_set")


def test_le_depot_du_persona_a_l_arborescence_du_depot_emploi():
    for chemin in [
        "profil.tex",
        "CLAUDE.md",
        "attentes.yaml",
        "entreprises_cibles.yaml",
        "cv/cv_template.tex",
        "lettre_motivation/lettre_template.tex",
    ]:
        assert (PERSONA / chemin).is_file(), chemin
    assert len(list((PERSONA / "projets").glob("*.md"))) == 2
    assert list((PERSONA / "cv").glob("cv_*.tex")), "au moins une Variante CV"


def test_chaque_candidature_du_persona_a_son_suivi_et_son_annonce():
    candidatures = [d for d in (PERSONA / "Candidatures").iterdir() if d.is_dir()]

    assert len(candidatures) == 2
    for dossier in candidatures:
        assert re.fullmatch(r"[\w-]+_\d{4}-\d{2}-\d{2}", dossier.name), dossier.name
        assert (dossier / "suivi.yaml").is_file()
        assert (dossier / "annonce.md").is_file()


DOCUMENTS_LATEX = [
    "cv/cv_data.tex",
    "cv/cv_ml.tex",
    "lettre_motivation/lettre_lumen_analytics.tex",
]


MACROS = {
    "cv/cv_template.tex": [r"\jobtitle", r"\cvaccroche"],
    "lettre_motivation/lettre_template.tex": [
        r"\entreprise",
        r"\poste",
        r"\recruteur",
        r"\formuleappel",
        r"\dateenvoi",
        r"\motivation",
    ],
    "lettre_motivation/lettre_lumen_analytics.tex": [r"\accroche", r"\valeur", r"\conclusion"],
}


@pytest.mark.parametrize(("fichier", "macros"), MACROS.items())
def test_les_templates_du_persona_utilisent_les_macros_du_depot_emploi(fichier, macros):
    source = (PERSONA / fichier).read_text(encoding="utf-8")

    assert [m for m in macros if m not in source] == []


@pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")
@pytest.mark.parametrize("document", DOCUMENTS_LATEX)
def test_les_templates_du_persona_compilent_avec_tex_live(document, tmp_path):
    depot = shutil.copytree(PERSONA, tmp_path / "depot")

    resultat = subprocess.run(
        ["latexmk", "-pdf", "-cd", "-interaction=nonstopmode", "-halt-on-error", document],
        cwd=depot,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert resultat.returncode == 0, resultat.stdout[-2000:]
    assert (depot / document).with_suffix(".pdf").is_file()


def test_l_exemple_d_attentes_du_depot_public_est_celui_du_persona():
    exemple = (RACINE / "attentes.example.yaml").read_text(encoding="utf-8")

    assert exemple == (PERSONA / "attentes.yaml").read_text(encoding="utf-8")


def test_le_golden_set_est_stratifie_comme_le_protocole_l_exige():
    offres = load_golden_set(PERSONA / "evaluation" / "golden_set")

    go = [o for o in offres if o.label.valeur == "go"]
    no_go = [o for o in offres if o.label.valeur == "no-go" and not o.label.eliminee]
    eliminees = [o for o in offres if o.label.eliminee]
    assert len(go) >= 5
    assert len(no_go) >= 5
    assert len(eliminees) >= 3


def test_le_golden_set_contient_chaque_piege_du_protocole():
    offres = load_golden_set(PERSONA / "evaluation" / "golden_set")

    pieges = {piege for offre in offres for piege in offre.pieges}

    assert pieges == {
        "esn_client_final",
        "fourchette_experience",
        "full_remote_hors_idf",
        "senior_sans_chiffre",
    }


def test_les_pieges_admis_par_les_attentes_ne_sont_pas_des_offres_eliminees():
    offres = load_golden_set(PERSONA / "evaluation" / "golden_set")
    admis = {"fourchette_experience", "full_remote_hors_idf"}

    pieges_admis = [o for o in offres if admis & set(o.pieges)]

    assert len(pieges_admis) == 2
    assert not any(o.label.eliminee for o in pieges_admis)
