"""Compilation LaTeX par le service Dépôt (ADR 0001, #57) : le seam est `compiler`."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from assistant_emploi.depot.compilation import ConfigCompilation
from assistant_emploi.depot.factice import depot_factice

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
CONFIG = ConfigCompilation(chemins_tex=(RACINE / "tests" / "tex",))

MOTIVATION = "Une motivation synthétique qui tient sur une page, sans rien promettre de plus."
LETTRE = (
    "\\def\\entreprise{Lumen Analytics}\n\\def\\poste{Data Scientist junior}\n"
    "\\def\\motivation{" + MOTIVATION + "}\n\\input{template}\n"
)
CV = (
    "\\def\\contentfile{fr_content}\n\\def\\jobtitle{Data Scientist junior}\n"
    "\\def\\cvaccroche{Data scientist junior.}\n\\input{cv_main}\n"
)

avec_tex = pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")
tex = pytest.mark.tex


@tex
@pytest.mark.skipif(not os.environ.get("CI"), reason="garde-fou de la CI uniquement")
def test_en_ci_les_tests_tex_ne_sont_jamais_ignores_faute_de_latexmk():
    assert shutil.which("latexmk"), "installer TeX Live dans le job tests-tex de la CI"


def service(tmp_path, source: Path = PERSONA, config: ConfigCompilation = CONFIG):
    return depot_factice(source, tmp_path / "factice", compilation=config)


def par_document(resultats):
    return {r.document: r for r in resultats}


def _plus_aucun_processus_dans_la_session(session: int) -> bool:
    """Seule la session de cette compilation : un `pgrep -f` sur le nom attrapait aussi les
    compilations des autres workers xdist."""
    for _ in range(40):
        restants = subprocess.run(["pgrep", "-s", str(session)], capture_output=True)
        if restants.returncode == 1:
            return True
        time.sleep(0.1)
    return False


# --- sans TeX : refus et échecs explicites ---------------------------------------------------


@pytest.mark.parametrize(
    "fin", ["\\input{/etc/passwd}", "\\input{autre}", "\\input{../cv/cv_main}", ""]
)
def test_un_input_final_hors_des_templates_connus_est_refuse_sans_compiler(tmp_path, fin):
    lettre = LETTRE.replace("\\input{template}", fin)

    resultats = par_document(service(tmp_path).compiler(lettre, CV))

    assert not resultats["lettre"].reussie
    assert "input" in resultats["lettre"].erreur
    assert resultats["lettre"].pages is None


def test_un_input_dans_un_commentaire_final_ne_compte_pas(tmp_path):
    lettre = LETTRE + "% \\input{template}\n"
    config = CONFIG.model_copy(update={"templates_lettre": ("template",)})

    resultat = par_document(service(tmp_path, config=config).compiler(lettre, CV))["lettre"]

    assert resultat.erreur is None or "input" not in resultat.erreur


def test_un_repertoire_manquant_donne_un_echec_explicite_pas_une_exception(tmp_path):
    sans_cv = tmp_path / "sans_cv"
    shutil.copytree(PERSONA, sans_cv)
    shutil.rmtree(sans_cv / "cv")

    resultats = par_document(service(tmp_path, source=sans_cv).compiler(LETTRE, CV))

    assert not resultats["cv"].reussie
    assert "cv/" in resultats["cv"].erreur


def test_un_latexmk_introuvable_donne_un_echec_explicite_pas_une_exception(tmp_path, monkeypatch):
    depot = service(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "vide"))

    resultats = depot.compiler(LETTRE, CV)

    assert [r.reussie for r in resultats] == [False, False]
    assert all(r.erreur for r in resultats)


# --- avec TeX Live ---------------------------------------------------------------------------


@tex
@avec_tex
def test_la_lettre_et_le_cv_compilent_sur_une_page_dans_une_copie_du_clone(tmp_path):
    depot = service(tmp_path)
    avant = sorted(p.name for p in (tmp_path / "factice" / "clone" / "cv").iterdir())

    resultats = par_document(depot.compiler(LETTRE, CV))

    assert (resultats["lettre"].reussie, resultats["lettre"].pages) == (True, 1)
    assert (resultats["cv"].reussie, resultats["cv"].pages) == (True, 1)
    assert sorted(p.name for p in (tmp_path / "factice" / "clone" / "cv").iterdir()) == avant


@tex
@avec_tex
def test_une_erreur_latex_est_un_resultat_en_echec_avec_la_ligne_fautive(tmp_path):
    lettre = LETTRE.replace(MOTIVATION, MOTIVATION + " \\commandeinconnue{x}")

    resultat = par_document(service(tmp_path).compiler(lettre, CV))["lettre"]

    assert not resultat.reussie
    assert "commandeinconnue" in resultat.erreur


@tex
@avec_tex
def test_une_lettre_trop_longue_donne_plusieurs_pages(tmp_path):
    lettre = LETTRE.replace(MOTIVATION, " ".join([MOTIVATION] * 80))

    resultat = par_document(service(tmp_path).compiler(lettre, CV))["lettre"]

    assert resultat.reussie
    assert resultat.pages == 2


@tex
@avec_tex
def test_au_delai_la_compilation_echoue_et_tout_le_groupe_de_processus_est_tue(
    tmp_path, monkeypatch
):
    lettre = LETTRE.replace(MOTIVATION, "\\def\\boucle{\\boucle}\\boucle")
    config = CONFIG.model_copy(update={"delai": 3.0})
    sessions: list[int] = []
    popen = subprocess.Popen

    def popen_note(*args, **kwargs):
        processus = popen(*args, **kwargs)
        if kwargs.get("start_new_session"):
            sessions.append(processus.pid)
        return processus

    monkeypatch.setattr(subprocess, "Popen", popen_note)

    resultat = par_document(service(tmp_path, config=config).compiler(lettre, CV))["lettre"]

    assert not resultat.reussie
    assert "délai" in resultat.erreur
    assert sessions, "aucune compilation lancée"
    assert all(map(_plus_aucun_processus_dans_la_session, sessions)), (
        "un processus TeX a survécu au délai"
    )


@tex
@avec_tex
def test_le_shell_escape_est_desactive(tmp_path):
    marque = tmp_path / "execute"
    lettre = LETTRE.replace(MOTIVATION, "\\immediate\\write18{touch " + str(marque) + "}")

    service(tmp_path).compiler(lettre, CV)

    assert not marque.exists()


@pytest.mark.parametrize(
    "texte", ["\\input{/etc/hostname}", "\\openin5=/etc/hostname", "\\usepackage{shellesc}"]
)
def test_un_texte_qui_lit_un_fichier_ou_charge_du_code_n_est_pas_compile(tmp_path, texte):
    lettre = LETTRE.replace(MOTIVATION, texte)

    resultat = par_document(service(tmp_path).compiler(lettre, CV))["lettre"]

    assert not resultat.reussie
    assert "refusé" in resultat.erreur


@tex
@avec_tex
def test_un_latexmkrc_du_depot_n_est_pas_execute(tmp_path):
    avec_rc = tmp_path / "avec_rc"
    shutil.copytree(PERSONA, avec_rc)
    marque = tmp_path / "rc_execute"
    (avec_rc / "lettre_motivation" / "latexmkrc").write_text(f"system('touch {marque}');\n")

    service(tmp_path, source=avec_rc).compiler(LETTRE, CV)

    assert not marque.exists()


def test_la_compilation_est_exposee_par_l_api_interne_au_client_du_depot(
    tmp_path, client_depot_http
):
    client = client_depot_http(service(tmp_path))

    resultats = par_document(client.compiler(LETTRE.replace("{template}", "{autre}"), CV))

    assert not resultats["lettre"].reussie
    assert "input" in resultats["lettre"].erreur
