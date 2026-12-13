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
from assistant_emploi.depot.fichiers import Brouillons, OffreSuivie
from assistant_emploi.depot.port import Depot, EcritureRefusee, NouvelleCandidature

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
        dossier,
        langue="fr",
        contenu="fr_content",
        jobtitle="Ingénieure ML",
        cvaccroche="J'évalue des modèles.",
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
    depot.ecrire_variante_cv(
        dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche="Accroche."
    )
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
    lettres = depot.contexte_redaction(dossier).lettres_validees
    assert validee in [lettre.tex for lettre in lettres]


def test_deux_candidatures_chez_la_meme_entreprise_ont_chacune_leurs_brouillons(depot):
    premiere = _candidature(depot, jour=dt.date(2026, 12, 1))
    seconde = _candidature(depot, jour=dt.date(2026, 12, 4))

    depot.ecrire_variante_cv(
        premiere, langue="fr", contenu="fr_content", jobtitle="A", cvaccroche="Première."
    )
    depot.ecrire_variante_cv(
        seconde, langue="fr", contenu="fr_content", jobtitle="B", cvaccroche="Seconde."
    )
    depot.ecrire_variante_cv(
        premiere, langue="fr", contenu="fr_content", jobtitle="A", cvaccroche="Réécrite."
    )

    assert depot.brouillons(premiere).cv.chemin == "cv/cv_fr_pixelia.tex"
    assert "Réécrite." in depot.brouillons(premiere).cv.tex
    assert depot.brouillons(seconde).cv.chemin == "cv/cv_fr_pixelia_2.tex"
    assert "Seconde." in depot.brouillons(seconde).cv.tex


@pytest.mark.tex
@avec_tex
def test_les_brouillons_compiles_laissent_leurs_pdf_a_cote_d_eux_sans_commit(depot, tmp_path):
    dossier = _candidature(depot)
    depot.ecrire_variante_cv(
        dossier,
        langue="fr",
        contenu="fr_content",
        jobtitle="Ingénieure ML",
        cvaccroche="J'évalue des modèles.",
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


def test_le_contexte_de_redaction_rassemble_en_une_lecture_ce_que_redige_l_agent(depot):
    dossier = _candidature(depot, entreprise="Lumen Analytics")

    contexte = depot.contexte_redaction(dossier)

    assert (contexte.candidature, contexte.entreprise) == (dossier, "lumen_analytics")
    assert contexte.claude_md == (PERSONA / "CLAUDE.md").read_text()
    assert {f.id for f in contexte.fiches_projet} == {
        "assistant_recherche_documentaire",
        "detection_anomalies_capteurs",
    }
    contenus = {(c.nom, c.chemin, c.langue) for c in contexte.contenus_cv}
    assert contenus == {
        ("eng_content", "cv/eng_content.tex", "en"),
        ("fr_content", "cv/fr_content.tex", "fr"),
    }
    assert (
        next(c for c in contexte.contenus_cv if c.nom == "fr_content").tex
        == (PERSONA / "cv" / "fr_content.tex").read_text()
    )
    [lettre] = contexte.lettres_validees  # lettre_exemple.tex n'est pas une lettre validée
    assert (lettre.chemin, lettre.entreprise, lettre.candidature) == (
        "lettre_motivation/lettre_lumen_analytics.tex",
        "lumen_analytics",
        None,
    )
    assert contexte.template_lettre.model_dump() == {
        "nom": "template",
        "langue": "fr",
        "lit_conclusion": True,
    }


@pytest.mark.parametrize(
    ("langue", "contenu"),
    [("en", "fr_content"), ("fr", "eng_content"), ("fr", "../projets/x"), ("fr", "cv/fr_content")],
)
def test_une_variante_cv_refuse_un_contenu_hors_de_la_langue_de_l_offre_ou_hors_de_cv(
    depot, langue, contenu
):
    dossier = _candidature(depot)

    with pytest.raises(EcritureRefusee):
        depot.ecrire_variante_cv(
            dossier, langue=langue, contenu=contenu, jobtitle="ML", cvaccroche="Accroche."
        )

    assert depot.brouillons(dossier).cv is None


@pytest.mark.parametrize("nom", ["input", "def", "documentclass", "jobtitle", "catcode"])
def test_une_lettre_n_accepte_que_les_macros_de_la_liste_blanche(depot, nom):
    dossier = _candidature(depot)

    with pytest.raises(EcritureRefusee):
        depot.ecrire_lettre(dossier, macros={"motivation": "Motivation.", nom: "valeur"})

    assert depot.brouillons(dossier).lettre is None


@pytest.mark.parametrize(
    "valeur",
    [
        "Voir \\input{/etc/passwd}.",
        "\\include{autre}",
        "\\openin1=secret",
        "\\immediate\\write18{ls}",
        "\\openout1=x",
        "\\catcode`\\@=11",
    ],
)
def test_une_valeur_de_macro_qui_lit_ou_ecrit_un_fichier_est_refusee_a_l_ecriture(depot, valeur):
    dossier = _candidature(depot)

    with pytest.raises(EcritureRefusee):
        depot.ecrire_lettre(dossier, macros={"motivation": valeur})
    with pytest.raises(EcritureRefusee):
        depot.ecrire_variante_cv(
            dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche=valeur
        )

    assert depot.brouillons(dossier) == Brouillons()


def test_le_contexte_relie_une_lettre_commitee_a_sa_candidature_et_lit_le_template_v2(tmp_path):
    persona = tmp_path / "persona"
    shutil.copytree(PERSONA, persona)
    lettres = persona / "lettre_motivation"
    (lettres / "template_v2.tex").write_text("\\documentclass{article}\n% \\conclusion\n")
    (lettres / "lettre_nebuleuse.tex").write_text(
        "% Brouillon de la Candidature Nebuleuse_2026-11-20, non commité.\n"
        "\\def\\motivation{M.}\n\\input{template_v2}\n"
    )
    depot = depot_factice(persona, tmp_path / "depot")
    dossier = _candidature(depot)

    contexte = depot.contexte_redaction(dossier)

    assert contexte.template_lettre.model_dump() == {
        "nom": "template_v2",
        "langue": "fr",
        "lit_conclusion": False,
    }
    candidatures = {x.entreprise: x.candidature for x in contexte.lettres_validees}
    assert candidatures == {"lumen_analytics": None, "nebuleuse": "Nebuleuse_2026-11-20"}


def test_la_lettre_de_la_candidature_vient_avec_le_template_qu_elle_charge(depot):
    dossier = _candidature(depot)
    assert depot.lettre_de_candidature(dossier) is None
    depot.ecrire_lettre(dossier, macros={"motivation": MOTIVATION})

    lettre = depot.lettre_de_candidature(dossier)

    assert lettre is not None
    assert "\\input{template}" in lettre.tex
    assert lettre.template_tex == (PERSONA / "lettre_motivation" / "template.tex").read_text(
        encoding="utf-8"
    )


def test_une_lettre_commitee_garde_le_template_qu_elle_charge_meme_si_un_autre_existe(tmp_path):
    persona = tmp_path / "persona"
    shutil.copytree(PERSONA, persona)
    lettres = persona / "lettre_motivation"
    (lettres / "template_v2.tex").write_text("\\documentclass{article}\n% v2\n")
    (lettres / "lettre_nebuleuse.tex").write_text(
        "% Brouillon de la Candidature Nebuleuse_2026-11-20, non commité.\n"
        "\\def\\motivation{M.}\n\\input{template}\n"
    )
    depot = depot_factice(persona, tmp_path / "depot")
    dossier = _candidature(depot, "Nebuleuse", dt.date(2026, 11, 20))

    lettre = depot.lettre_de_candidature(dossier)

    assert lettre is not None and "\\def\\motivation{M.}" in lettre.tex
    assert lettre.template_tex == (lettres / "template.tex").read_text(encoding="utf-8")


def test_une_entreprise_inconnue_a_un_nom_de_fichier_coherent_avec_son_dossier():
    from assistant_emploi.depot.brouillons import nom_entreprise

    assert nom_entreprise("Lumen Analytics") == "lumen_analytics"
    assert nom_entreprise("") == "entreprise_inconnue"
