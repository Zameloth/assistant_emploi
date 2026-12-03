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


VARIANTE_CV = re.compile(r"cv_(fr|eng)_[a-z0-9_]+\.tex")
CV = PERSONA / "cv"
LETTRES = PERSONA / "lettre_motivation"


def _variantes_cv() -> list[Path]:
    return sorted(c for c in CV.glob("cv_*.tex") if VARIANTE_CV.fullmatch(c.name))


def _lettres() -> list[Path]:
    return sorted(LETTRES.glob("lettre_*.tex"))


def test_le_depot_du_persona_a_l_arborescence_du_depot_emploi():
    for chemin in [
        "CLAUDE.md",
        "attentes.yaml",
        "entreprises_cibles.yaml",
        "cv/cv_main.tex",
        "lettre_motivation/profil.tex",
        "lettre_motivation/template.tex",
    ]:
        assert (PERSONA / chemin).is_file(), chemin
    assert len(list((PERSONA / "projets").glob("*.md"))) == 2
    assert list(CV.glob("fr_content*.tex")) and list(CV.glob("eng_content*.tex"))
    langues = {VARIANTE_CV.fullmatch(c.name).group(1) for c in _variantes_cv()}
    assert langues == {"fr", "eng"}, "au moins une Variante CV FR et une ENG"
    assert _lettres()


def test_chaque_candidature_du_persona_a_son_suivi_et_son_annonce():
    candidatures = [d for d in (PERSONA / "Candidatures").iterdir() if d.is_dir()]

    assert len(candidatures) == 2
    for dossier in candidatures:
        assert re.fullmatch(r"[\w-]+_\d{4}-\d{2}-\d{2}", dossier.name), dossier.name
        assert (dossier / "suivi.yaml").is_file()
        assert (dossier / "annonce.md").is_file()


def test_le_profil_du_persona_definit_les_macros_d_identite():
    source = (LETTRES / "profil.tex").read_text(encoding="utf-8")

    for macro in ["nom", "email", "telephone", "linkedin", "github", "villeperso"]:
        assert f"\\newcommand{{\\{macro}}}" in source, macro


def test_chaque_variante_cv_definit_ses_macros_puis_inclut_cv_main():
    assert r"{altacv}" in (CV / "cv_main.tex").read_text(encoding="utf-8")
    for variante in _variantes_cv():
        source = variante.read_text(encoding="utf-8")

        for macro in [r"\def\contentfile", r"\def\jobtitle", r"\def\cvaccroche"]:
            assert macro in source, (variante.name, macro)
        assert source.rstrip().endswith(r"\input{cv_main}"), variante.name
        contenu = re.search(r"\\def\\contentfile\{(\w+)\}", source).group(1)
        assert (CV / f"{contenu}.tex").is_file(), (variante.name, contenu)


def test_le_template_de_lettre_donne_des_valeurs_par_defaut_aux_macros():
    source = (LETTRES / "template.tex").read_text(encoding="utf-8")

    assert r"\input{profil}" in source
    for macro in ["entreprise", "poste", "recruteur", "formuleappel", "dateenvoi", "accroche"]:
        assert f"\\providecommand{{\\{macro}}}" in source, macro
    for paragraphe in ["valeur", "motivation", "conclusion"]:
        assert f"\\ifdefined\\{paragraphe}" in source or (
            f"\\providecommand{{\\{paragraphe}}}" in source
        ), paragraphe


def test_chaque_lettre_definit_ses_macros_puis_inclut_le_template():
    for lettre in _lettres():
        source = lettre.read_text(encoding="utf-8")

        assert r"\def\entreprise" in source, lettre.name
        assert source.rstrip().endswith(r"\input{template}"), lettre.name


ALTACV_DE_SECOURS = RACINE / "tests" / "tex" / "altacv.cls"


def _altacv_installe() -> bool:
    """altacv manque à certaines distributions TeX Live : le vrai Dépôt l'embarque dans cv/."""
    kpsewhich = subprocess.run(["kpsewhich", "altacv.cls"], capture_output=True, text=True)
    return bool(kpsewhich.stdout.strip())


def _documents_latex() -> list[str]:
    return [p.relative_to(PERSONA).as_posix() for p in _variantes_cv() + _lettres()]


@pytest.mark.tex
@pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")
@pytest.mark.parametrize("document", _documents_latex())
def test_les_templates_du_persona_compilent_avec_tex_live(document, tmp_path):
    depot = shutil.copytree(PERSONA, tmp_path / "depot")
    if not _altacv_installe():
        shutil.copy(ALTACV_DE_SECOURS, depot / "cv")

    resultat = subprocess.run(
        ["latexmk", "-pdf", "-cd", "-interaction=nonstopmode", "-halt-on-error", document],
        cwd=depot,
        capture_output=True,
        text=True,
        timeout=180,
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
