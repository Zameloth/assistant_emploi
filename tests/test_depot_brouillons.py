"""Les brouillons du Dossier de candidature dans le Dépôt emploi (#58) : la Variante CV et la
lettre d'une Candidature « en préparation », écrites sans commit, puis compilées en PDF.

Testés en direct (adaptateur factice) et à travers l'API HTTP interne (client HTTP réel).
"""

import datetime as dt
import shutil
from pathlib import Path

import pytest

from assistant_emploi.depot.compilation import ConfigCompilation
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import Depot, NouvelleCandidature

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
JOUR = dt.date(2026, 12, 4)
CONFIG = ConfigCompilation(chemins_tex=(RACINE / "tests" / "tex",))
MOTIVATION = (
    "Dans un projet personnel, j'ai construit un jeu de 60 questions pour évaluer un assistant "
    "de recherche documentaire."
)

avec_tex = pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")


@pytest.fixture(params=["factice", "http"])
def depot(request, tmp_path, client_depot_http) -> Depot:
    service = depot_factice(PERSONA, tmp_path / "depot", compilation=CONFIG)
    return service if request.param == "factice" else client_depot_http(service)


def _candidature(depot: Depot, entreprise: str = "Pixelia", jour: dt.date = JOUR) -> str:
    return depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise=entreprise, source="LinkedIn"),
            date=jour,
        )
    )


def test_une_variante_cv_ecrite_se_relit_dans_les_brouillons_de_la_candidature(depot):
    dossier = _candidature(depot)

    chemin = depot.ecrire_variante_cv(
        dossier, contenu="fr_content", jobtitle="Ingénieure ML", cvaccroche="J'évalue des modèles."
    )

    brouillon = depot.brouillons(dossier).cv
    assert chemin == brouillon.chemin == "cv/cv_fr_pixelia.tex"
    assert "\\def\\contentfile{fr_content}" in brouillon.tex
    assert "\\def\\jobtitle{Ingénieure ML}" in brouillon.tex
    assert "\\def\\cvaccroche{J'évalue des modèles.}" in brouillon.tex
    assert brouillon.tex.rstrip().endswith("\\input{cv_main}")


def test_une_lettre_ecrite_definit_ses_macros_puis_charge_le_template_du_depot(depot):
    dossier = _candidature(depot, entreprise="Atelier Quantique")

    chemin = depot.ecrire_lettre(
        dossier,
        macros={"entreprise": "Atelier Quantique", "motivation": "Je veux {\\bf mesurer}."},
    )

    lettre = depot.brouillons(dossier).lettre
    assert chemin == lettre.chemin == "lettre_motivation/lettre_atelier_quantique.tex"
    assert "\\def\\entreprise{Atelier Quantique}" in lettre.tex
    assert "\\def\\motivation{Je veux {\\bf mesurer}.}" in lettre.tex
    assert lettre.tex.rstrip().endswith("\\input{template}")


def test_les_brouillons_ne_sont_jamais_commites_et_survivent_aux_ecritures_suivantes(depot):
    dossier = _candidature(depot)
    depot.ecrire_variante_cv(dossier, contenu="fr_content", jobtitle="ML", cvaccroche="Accroche.")
    depot.ecrire_lettre(dossier, macros={"motivation": "Motivation."})

    _candidature(depot, entreprise="Nébuleuse")  # une écriture commitée et poussée ensuite

    suivis = depot.modifications_depuis(None).chemins
    assert "cv/cv_fr_pixelia.tex" not in suivis
    assert "lettre_motivation/lettre_pixelia.tex" not in suivis
    brouillons = depot.brouillons(dossier)
    assert "Accroche." in brouillons.cv.tex
    assert "Motivation." in brouillons.lettre.tex


def test_une_lettre_validee_de_meme_nom_n_est_jamais_ecrasee(depot):
    dossier = _candidature(depot, entreprise="Lumen Analytics")
    validee = (PERSONA / "lettre_motivation" / "lettre_lumen_analytics.tex").read_text()

    chemin = depot.ecrire_lettre(dossier, macros={"motivation": "Nouvelle motivation."})

    assert chemin == "lettre_motivation/lettre_lumen_analytics_2.tex"
    assert "Nouvelle motivation." in depot.brouillons(dossier).lettre.tex
    assert (
        "lettre_motivation/lettre_lumen_analytics.tex" in depot.modifications_depuis(None).chemins
    )
    assert validee in [lettre.tex for lettre in depot.lettres_validees()]


def test_deux_candidatures_chez_la_meme_entreprise_ont_chacune_leurs_brouillons(depot):
    premiere = _candidature(depot, jour=dt.date(2026, 12, 1))
    seconde = _candidature(depot, jour=dt.date(2026, 12, 4))

    depot.ecrire_variante_cv(premiere, contenu="fr_content", jobtitle="A", cvaccroche="Première.")
    depot.ecrire_variante_cv(seconde, contenu="fr_content", jobtitle="B", cvaccroche="Seconde.")
    depot.ecrire_variante_cv(premiere, contenu="fr_content", jobtitle="A", cvaccroche="Réécrite.")

    assert depot.brouillons(premiere).cv.chemin == "cv/cv_fr_pixelia.tex"
    assert "Réécrite." in depot.brouillons(premiere).cv.tex
    assert depot.brouillons(seconde).cv.chemin == "cv/cv_fr_pixelia_2.tex"
    assert "Seconde." in depot.brouillons(seconde).cv.tex


@pytest.mark.tex
@avec_tex
def test_les_brouillons_compiles_laissent_leurs_pdf_a_cote_d_eux_sans_commit(depot, tmp_path):
    dossier = _candidature(depot)
    depot.ecrire_variante_cv(
        dossier, contenu="fr_content", jobtitle="Ingénieure ML", cvaccroche="J'évalue des modèles."
    )
    depot.ecrire_lettre(
        dossier,
        macros={"entreprise": "Pixelia", "poste": "Ingénieur ML", "motivation": MOTIVATION},
    )

    resultats = {r.document: r for r in depot.compiler_brouillons(dossier)}

    assert {d: (r.reussie, r.pages) for d, r in resultats.items()} == {
        "lettre": (True, 1),
        "cv": (True, 1),
    }
    brouillons = depot.brouillons(dossier)
    assert (brouillons.cv.pdf, brouillons.lettre.pdf) == (
        "cv/cv_fr_pixelia.pdf",
        "lettre_motivation/lettre_pixelia.pdf",
    )
    clone = tmp_path / "depot" / "clone"
    assert (clone / brouillons.cv.pdf).read_bytes().startswith(b"%PDF")
    assert (clone / brouillons.lettre.pdf).read_bytes().startswith(b"%PDF")
    assert brouillons.cv.pdf not in depot.modifications_depuis(None).chemins


def test_compiler_sans_brouillon_donne_un_echec_explicite(depot):
    dossier = _candidature(depot)

    resultats = {r.document: r for r in depot.compiler_brouillons(dossier)}

    assert not resultats["cv"].reussie and not resultats["lettre"].reussie
    assert "brouillon" in resultats["cv"].erreur


def test_les_fichiers_de_contenu_du_cv_et_le_claude_md_se_lisent_par_le_port(depot):
    contenus = {contenu.nom: contenu for contenu in depot.contenus_cv()}

    assert sorted(contenus) == ["eng_content", "fr_content"]
    assert contenus["eng_content"].langue == "en"
    assert contenus["fr_content"].langue == "fr"
    assert contenus["fr_content"].tex == (PERSONA / "cv" / "fr_content.tex").read_text()
    assert depot.claude_md() == (PERSONA / "CLAUDE.md").read_text()
