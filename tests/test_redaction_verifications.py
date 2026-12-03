"""Vérifications déterministes de rédaction (#57) : le seam est `verifier_redaction`.

Les sorties de l'agent sont synthétiques (persona « Camille Martin ») ; les templates du
persona ne sont jamais contrôlés, seulement le texte que l'agent y injecte.
"""

import os
import shutil
from pathlib import Path

import pytest

from assistant_emploi.redaction import (
    Citation,
    ConfigVerification,
    EntreeVerification,
    IdControle,
    OffreVisee,
    RapportVerification,
    Statut,
    termes_pas_d_experience,
    verifier_redaction,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"

OFFRE = OffreVisee(
    entreprise="Lumen Analytics",
    intitule="Data Scientist junior",
    langue="fr",
    contrat="cdi",
)

MOTIVATION = (
    "Dans un projet personnel, j'ai construit un jeu de 60 questions pour évaluer un "
    "assistant de recherche documentaire. Juger un modèle sur des cas écrits à la main est "
    "ce que je voudrais faire sur vos prévisions, avec la même exigence de mesure."
)

LETTRE_OK = (
    "\\def\\entreprise{Lumen Analytics}\n"
    "\\def\\poste{Data Scientist junior}\n"
    "\\def\\dateenvoi{14 octobre 2026}\n"
    "\\def\\motivation{" + MOTIVATION + "}\n"
    "\\input{template}\n"
)

CV_OK = (
    "\\def\\contentfile{fr_content}\n"
    "\\def\\jobtitle{Data Scientist junior}\n"
    "\\def\\cvaccroche{Data scientist junior, je conçois des modèles et je les évalue.}\n"
    "\\input{cv_main}\n"
)


def verifier(*, lettre: str = LETTRE_OK, cv: str = CV_OK, **entree):
    """Lance les vérifications sans compiler (la compilation a ses propres tests)."""
    parametres = {"offre": OFFRE, "lettre_tex": lettre, "cv_tex": cv} | entree
    return verifier_redaction(EntreeVerification(**parametres), ConfigVerification(compiler=False))


def controle(rapport, identifiant: IdControle):
    return next(c for c in rapport.controles if c.id == identifiant)


def test_des_sorties_conformes_passent_le_controle_des_macros():
    rapport = verifier()

    assert controle(rapport, IdControle.MACROS_AUTORISEES).statut == Statut.OK


def test_une_macro_hors_perimetre_fait_echouer_le_controle_des_macros():
    lettre = LETTRE_OK.replace("\\input{template}", "\\def\\nom{Quelqu'un}\n\\input{template}")

    c = controle(verifier(lettre=lettre), IdControle.MACROS_AUTORISEES)

    assert c.statut == Statut.ECHEC
    assert c.details[0].code == "macro_interdite"
    assert c.details[0].document == "lettre"
    assert c.details[0].macro == "nom"


def _avec_surcharge(nom: str) -> str:
    return LETTRE_OK.replace(
        "\\input{template}", f"\\def\\{nom}{{Un autre texte.}}\n\\input{{template}}"
    )


def test_une_surcharge_sans_justification_echoue_et_avec_justification_passe():
    lettre = _avec_surcharge("accroche")

    sans = controle(verifier(lettre=lettre), IdControle.MACROS_AUTORISEES)
    avec = controle(
        verifier(lettre=lettre, justifications={"accroche": "L'offre cite un fait précis."}),
        IdControle.MACROS_AUTORISEES,
    )

    assert sans.statut == Statut.ECHEC
    assert sans.details[0].code == "justification_manquante"
    assert sans.details[0].macro == "accroche"
    assert avec.statut == Statut.OK


def test_une_justification_vide_ne_compte_pas():
    c = controle(
        verifier(lettre=_avec_surcharge("valeur"), justifications={"valeur": "  "}),
        IdControle.MACROS_AUTORISEES,
    )

    assert c.statut == Statut.ECHEC


def test_conclusion_est_surchargee_d_office_quand_le_contrat_n_est_pas_un_cdi():
    lettre = _avec_surcharge("conclusion")
    cdd = OFFRE.model_copy(update={"contrat": "cdd"})
    cdi = OFFRE.model_copy(update={"contrat": "cdi"})

    assert controle(verifier(lettre=lettre, offre=cdd), IdControle.MACROS_AUTORISEES).statut == (
        Statut.OK
    )
    assert controle(verifier(lettre=lettre, offre=cdi), IdControle.MACROS_AUTORISEES).statut == (
        Statut.ECHEC
    )


def test_la_variante_cv_ne_peut_definir_que_son_titre_son_accroche_et_son_contenu():
    cv = CV_OK.replace("\\input{cv_main}", "\\def\\email{x@example.com}\n\\input{cv_main}")

    c = controle(verifier(cv=cv), IdControle.MACROS_AUTORISEES)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].document, c.details[0].macro) == ("cv", "email")


def test_du_contenu_hors_definition_de_macro_est_refuse():
    lettre = LETTRE_OK.replace("\\input{template}", "Bonjour\n\\input{template}")

    c = controle(verifier(lettre=lettre), IdControle.MACROS_AUTORISEES)

    assert c.statut == Statut.ECHEC
    assert c.details[0].code == "contenu_hors_macro"


def test_une_macro_obligatoire_absente_echoue():
    lettre = LETTRE_OK.replace("\\def\\motivation{" + MOTIVATION + "}\n", "")
    cv = CV_OK.replace("\\def\\jobtitle{Data Scientist junior}\n", "")

    details = controle(verifier(lettre=lettre, cv=cv), IdControle.MACROS_AUTORISEES).details

    assert {(d.code, d.document, d.macro) for d in details} == {
        ("macro_obligatoire_absente", "lettre", "motivation"),
        ("macro_obligatoire_absente", "cv", "jobtitle"),
    }


def test_les_macros_en_commentaire_ou_dans_une_accolade_ne_comptent_pas():
    lettre = LETTRE_OK.replace(
        "\\input{template}",
        "% \\def\\nom{x}\n\\def\\recruteur{M. \\textbf{X} {Y}}\n\\input{template}",
    )

    assert controle(verifier(lettre=lettre), IdControle.MACROS_AUTORISEES).statut == Statut.OK


def _lettre_avec_motivation(texte: str) -> str:
    return LETTRE_OK.replace(MOTIVATION, texte)


@pytest.mark.parametrize("tiret", ["—", "---", "–", "--"])
def test_un_tiret_d_incise_dans_la_lettre_echoue(tiret):
    lettre = _lettre_avec_motivation(
        f"{MOTIVATION} Cette mesure {tiret} faite à la main {tiret} compte."
    )

    c = controle(verifier(lettre=lettre), IdControle.TIRETS)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].document, c.details[0].macro) == ("lettre", "motivation")


def test_un_tiret_d_incise_dans_l_accroche_du_cv_echoue():
    cv = CV_OK.replace("junior, je", "junior — je")

    c = controle(verifier(cv=cv), IdControle.TIRETS)

    assert (c.statut, c.details[0].document, c.details[0].macro) == (
        Statut.ECHEC,
        "cv",
        "cvaccroche",
    )


@pytest.mark.parametrize("intervalle", ["2024--2026", "2024–2026", "2024 -- 2026"])
def test_un_intervalle_n_est_pas_un_tiret_d_incise(intervalle):
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Mon stage a duré {intervalle}.")

    assert controle(verifier(lettre=lettre), IdControle.TIRETS).statut == Statut.OK


def test_le_trait_d_union_n_est_pas_un_tiret():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Un rapport quotidien, c'est-à-dire fiable.")

    assert controle(verifier(lettre=lettre), IdControle.TIRETS).statut == Statut.OK


@pytest.mark.parametrize("environnement", ["itemize", "enumerate"])
def test_un_environnement_de_liste_echoue(environnement):
    corps = f"\\begin{{{environnement}}}\\item Un\\item Deux\\end{{{environnement}}}"
    lettre = _lettre_avec_motivation(f"{MOTIVATION} {corps}")

    c = controle(verifier(lettre=lettre), IdControle.LISTES)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].document, c.details[0].macro) == ("lettre", "motivation")


@pytest.mark.parametrize("puce", ["-", "•", "*"])
def test_une_ligne_qui_commence_par_une_puce_echoue(puce):
    lettre = _lettre_avec_motivation(f"{MOTIVATION}\n  {puce} un point isolé\n")

    c = controle(verifier(lettre=lettre), IdControle.LISTES)

    assert c.statut == Statut.ECHEC
    assert c.details[0].code == "puce"


def test_une_prose_sans_liste_passe():
    assert controle(verifier(), IdControle.LISTES).statut == Statut.OK


def test_les_listes_des_contenus_et_templates_ne_sont_pas_controlees():
    # fr_content.tex et template.tex du persona contiennent des itemize : la Variante CV
    # écrite par l'agent ne les contient pas, et seul son texte est contrôlé.
    assert "itemize" in (PERSONA / "cv" / "fr_content.tex").read_text(encoding="utf-8")
    assert controle(verifier(), IdControle.LISTES).statut == Statut.OK


def test_la_liste_pas_d_experience_se_lit_dans_le_claude_md_du_depot():
    claude_md = (PERSONA / "CLAUDE.md").read_text(encoding="utf-8")

    assert termes_pas_d_experience(claude_md) == [
        "Kubernetes en production",
        "entraînement distribué multi-GPU",
        "Spark",
        "management d'équipe",
    ]


TERMES = ["Spark", "management d'équipe"]


def test_un_terme_de_la_liste_pas_d_experience_fait_echouer_le_controle():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} J'ai aussi pratiqué {{SPARK}} en stage.")
    lettre = lettre.replace("{SPARK}", "\\textbf{spark}")

    c = controle(verifier(lettre=lettre, termes_interdits=TERMES), IdControle.TERMES_INTERDITS)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("terme_interdit", "motivation")
    assert "Spark" in c.details[0].message


def test_le_terme_est_cherche_sans_tenir_compte_des_accents_ni_de_la_casse_dans_le_cv():
    cv = CV_OK.replace("je les évalue", "je pratique le MANAGEMENT D’EQUIPE")

    c = controle(verifier(cv=cv, termes_interdits=TERMES), IdControle.TERMES_INTERDITS)

    assert (c.statut, c.details[0].document) == (Statut.ECHEC, "cv")


def test_un_mot_qui_contient_seulement_le_terme_ne_declenche_pas():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Le sparkline de la page est lisible.")

    c = controle(verifier(lettre=lettre, termes_interdits=TERMES), IdControle.TERMES_INTERDITS)

    assert c.statut == Statut.OK


def test_sans_terme_interdit_dans_le_texte_le_controle_passe():
    c = controle(verifier(termes_interdits=TERMES), IdControle.TERMES_INTERDITS)

    assert c.statut == Statut.OK


FICHES = {p.stem: p.read_text(encoding="utf-8") for p in (PERSONA / "projets").glob("*.md")}
PASSAGE = "L'autoencodeur retient : rappel de 0,82 sur les pannes étiquetées, contre 0,61"


def test_une_citation_mot_pour_mot_d_une_fiche_existante_passe():
    citations = [Citation(fiche_id="detection_anomalies_capteurs", passage=PASSAGE)]

    c = controle(verifier(citations=citations, fiches=FICHES), IdControle.FICHES_CITEES)

    assert c.statut == Statut.OK


def test_un_fiche_id_inconnu_echoue():
    citations = [Citation(fiche_id="projet_imaginaire", passage=PASSAGE)]

    c = controle(verifier(citations=citations, fiches=FICHES), IdControle.FICHES_CITEES)

    assert c.statut == Statut.ECHEC
    assert c.details[0].code == "fiche_inconnue"
    assert c.details[0].extrait == "projet_imaginaire"


def test_un_passage_reformule_echoue():
    citations = [
        Citation(
            fiche_id="detection_anomalies_capteurs",
            passage="L'autoencodeur atteint un rappel de 0,82 sur les pannes.",
        )
    ]

    c = controle(verifier(citations=citations, fiches=FICHES), IdControle.FICHES_CITEES)

    assert c.statut == Statut.ECHEC
    assert c.details[0].code == "passage_introuvable"


def test_un_passage_cite_dans_la_mauvaise_fiche_echoue():
    citations = [Citation(fiche_id="assistant_recherche_documentaire", passage=PASSAGE)]

    c = controle(verifier(citations=citations, fiches=FICHES), IdControle.FICHES_CITEES)

    assert c.statut == Statut.ECHEC
    assert c.details[0].code == "passage_introuvable"


def _avec_entreprise_et_poste(entreprise: str, poste: str) -> str:
    return LETTRE_OK.replace("Lumen Analytics}", entreprise + "}").replace(
        "Data Scientist junior}", poste + "}"
    )


def test_entreprise_et_poste_identiques_a_l_offre_passent():
    assert controle(verifier(), IdControle.ENTREPRISE_POSTE).statut == Statut.OK


def test_le_poste_feminise_ou_avec_mention_de_genre_reste_coherent():
    offre = OFFRE.model_copy(update={"intitule": "Ingénieur Machine Learning junior (H/F)"})
    lettre = _avec_entreprise_et_poste("lumen analytics", "Ingénieure Machine Learning junior")

    assert controle(verifier(lettre=lettre, offre=offre), IdControle.ENTREPRISE_POSTE).statut == (
        Statut.OK
    )


def test_une_entreprise_differente_de_l_offre_echoue():
    lettre = _avec_entreprise_et_poste("Atelier Quantique", "Data Scientist junior")

    c = controle(verifier(lettre=lettre), IdControle.ENTREPRISE_POSTE)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("entreprise_incoherente", "entreprise")


def test_un_poste_different_de_l_offre_echoue():
    lettre = _avec_entreprise_et_poste("Lumen Analytics", "Responsable marketing")

    c = controle(verifier(lettre=lettre), IdControle.ENTREPRISE_POSTE)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("poste_incoherent", "poste")


def test_le_seuil_de_similarite_du_poste_est_configurable():
    lettre = _avec_entreprise_et_poste("Lumen Analytics", "Data Scientist senior")
    entree = EntreeVerification(offre=OFFRE, lettre_tex=lettre, cv_tex=CV_OK)

    souple = verifier_redaction(entree, ConfigVerification(compiler=False, similarite_poste=0.6))
    strict = verifier_redaction(entree, ConfigVerification(compiler=False, similarite_poste=0.99))

    assert controle(souple, IdControle.ENTREPRISE_POSTE).statut == Statut.OK
    assert controle(strict, IdControle.ENTREPRISE_POSTE).statut == Statut.ECHEC


MOTIVATION_EN = (
    "In a personal project, I built a set of 60 questions to evaluate a document search "
    "assistant. Judging a model on hand-written cases is what I would like to do with your "
    "forecasts, and the same care for measurement would apply to the whole team."
)
CV_EN = (
    "\\def\\contentfile{eng_content}\n\\def\\jobtitle{Junior Data Scientist}\n"
    "\\def\\cvaccroche{Junior data scientist, I design models and I evaluate them on "
    "hand-built test sets.}\n\\input{cv_main}\n"
)


def test_une_lettre_en_francais_pour_une_offre_en_francais_passe():
    assert controle(verifier(), IdControle.LANGUE).statut == Statut.OK


def test_une_lettre_en_anglais_pour_une_offre_en_francais_echoue():
    lettre = _lettre_avec_motivation(MOTIVATION_EN)

    c = controle(verifier(lettre=lettre), IdControle.LANGUE)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].code, c.details[0].document, c.details[0].macro) == (
        "langue_differente",
        "lettre",
        "motivation",
    )


def test_un_cv_en_francais_pour_une_offre_en_anglais_echoue():
    offre = OFFRE.model_copy(update={"langue": "en"})
    lettre = _lettre_avec_motivation(MOTIVATION_EN)

    c = controle(verifier(lettre=lettre, cv=CV_OK, offre=offre), IdControle.LANGUE)

    assert [(d.document, d.macro) for d in c.details] == [("cv", "cvaccroche")]
    assert controle(verifier(lettre=lettre, cv=CV_EN, offre=offre), IdControle.LANGUE).statut == (
        Statut.OK
    )


def test_la_langue_de_l_offre_est_deduite_de_son_texte_si_elle_n_est_pas_donnee():
    annonce = (PERSONA / "Candidatures" / "Lumen-Analytics_2026-10-14" / "annonce.md").read_text(
        encoding="utf-8"
    )
    offre = OFFRE.model_copy(update={"langue": None, "texte": annonce})

    assert controle(verifier(offre=offre), IdControle.LANGUE).statut == Statut.OK
    lettre = _lettre_avec_motivation(MOTIVATION_EN)
    assert controle(verifier(lettre=lettre, offre=offre), IdControle.LANGUE).statut == Statut.ECHEC


def test_sans_langue_ni_texte_d_offre_le_controle_n_est_pas_evalue():
    offre = OFFRE.model_copy(update={"langue": None})

    assert controle(verifier(offre=offre), IdControle.LANGUE).statut == Statut.NON_EVALUE


def test_une_motivation_dans_la_fourchette_passe():
    assert controle(verifier(), IdControle.LONGUEUR_MOTIVATION).statut == Statut.OK


def test_une_motivation_trop_courte_ou_trop_longue_echoue():
    courte = _lettre_avec_motivation("Je suis motivée par votre offre.")
    longue = _lettre_avec_motivation(" ".join(["mot"] * 400))

    c_courte = controle(verifier(lettre=courte), IdControle.LONGUEUR_MOTIVATION)
    c_longue = controle(verifier(lettre=longue), IdControle.LONGUEUR_MOTIVATION)

    assert (c_courte.statut, c_courte.details[0].code) == (Statut.ECHEC, "motivation_trop_courte")
    assert (c_longue.statut, c_longue.details[0].code) == (Statut.ECHEC, "motivation_trop_longue")
    assert c_longue.details[0].macro == "motivation"


def test_la_fourchette_de_longueur_est_configurable():
    entree = EntreeVerification(offre=OFFRE, lettre_tex=LETTRE_OK, cv_tex=CV_OK)

    etroite = verifier_redaction(
        entree, ConfigVerification(compiler=False, motivation_mots_min=5, motivation_mots_max=10)
    )

    assert controle(etroite, IdControle.LONGUEUR_MOTIVATION).statut == Statut.ECHEC


def test_les_commandes_latex_ne_comptent_pas_comme_des_mots():
    lettre = _lettre_avec_motivation("\\textbf{" + "mot " * 10 + "}" + "\\emph{a} " * 25)

    # 10 + 25 mots, pas 35 commandes en plus
    assert controle(verifier(lettre=lettre), IdControle.LONGUEUR_MOTIVATION).statut == Statut.OK


def test_sans_motivation_la_longueur_n_est_pas_evaluee():
    lettre = LETTRE_OK.replace("\\def\\motivation{" + MOTIVATION + "}\n", "")

    assert (
        controle(verifier(lettre=lettre), IdControle.LONGUEUR_MOTIVATION).statut
        == Statut.NON_EVALUE
    )


def test_sans_compilation_les_controles_de_compilation_ne_sont_pas_evalues():
    rapport = verifier()

    assert controle(rapport, IdControle.COMPILATION).statut == Statut.NON_EVALUE
    assert controle(rapport, IdControle.UNE_PAGE).statut == Statut.NON_EVALUE
    assert not rapport.reussi


avec_tex = pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")


@pytest.mark.skipif(not os.environ.get("CI"), reason="garde-fou de la CI uniquement")
def test_en_ci_les_tests_de_compilation_ne_sont_jamais_ignores_faute_de_tex():
    assert shutil.which("latexmk"), "installer TeX Live dans .github/workflows/ci.yml"


def compiler(*, lettre: str = LETTRE_OK, cv: str = CV_OK):
    entree = EntreeVerification(offre=OFFRE, lettre_tex=lettre, cv_tex=cv, depot=PERSONA)
    config = ConfigVerification(chemins_tex=(RACINE / "tests" / "tex",))
    return verifier_redaction(entree, config)


@avec_tex
def test_une_lettre_et_un_cv_qui_compilent_sur_une_page_passent():
    rapport = compiler()

    assert controle(rapport, IdControle.COMPILATION).statut == Statut.OK
    assert controle(rapport, IdControle.UNE_PAGE).statut == Statut.OK


@avec_tex
def test_une_macro_latex_inconnue_fait_echouer_la_compilation_de_la_lettre():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} \\commandeinconnue{{x}}")

    rapport = compiler(lettre=lettre)

    c = controle(rapport, IdControle.COMPILATION)
    assert c.statut == Statut.ECHEC
    assert (c.details[0].code, c.details[0].document) == ("compilation_echouee", "lettre")
    assert "commandeinconnue" in c.details[0].extrait
    assert controle(rapport, IdControle.UNE_PAGE).statut == Statut.NON_EVALUE


@avec_tex
def test_une_lettre_de_deux_pages_fait_echouer_le_controle_une_page():
    lettre = _lettre_avec_motivation(" ".join([MOTIVATION] * 30))

    c = controle(compiler(lettre=lettre), IdControle.UNE_PAGE)

    assert c.statut == Statut.ECHEC
    assert (c.details[0].code, c.details[0].document) == ("pages_en_trop", "lettre")
    assert "2" in c.details[0].message


@avec_tex
def test_un_cv_de_deux_pages_fait_echouer_le_controle_une_page():
    cv = CV_OK.replace(
        "\\def\\cvaccroche{Data scientist junior, je conçois des modèles et je les évalue.}",
        "\\def\\cvaccroche{" + "Je conçois des modèles et je les évalue. " * 150 + "}",
    )

    c = controle(compiler(cv=cv), IdControle.UNE_PAGE)

    assert c.statut == Statut.ECHEC
    assert c.details[0].document == "cv"


@avec_tex
def test_la_compilation_ne_modifie_pas_le_depot():
    avant = sorted(p.name for p in (PERSONA / "cv").iterdir())

    compiler()

    assert sorted(p.name for p in (PERSONA / "cv").iterdir()) == avant


@avec_tex
def test_le_rapport_complet_d_une_redaction_conforme_est_reussi_et_serialisable():
    entree = EntreeVerification(
        offre=OFFRE,
        lettre_tex=LETTRE_OK,
        cv_tex=CV_OK,
        citations=[Citation(fiche_id="detection_anomalies_capteurs", passage=PASSAGE)],
        fiches=FICHES,
        termes_interdits=termes_pas_d_experience((PERSONA / "CLAUDE.md").read_text("utf-8")),
        depot=PERSONA,
    )

    rapport = verifier_redaction(
        entree, ConfigVerification(chemins_tex=(RACINE / "tests" / "tex",))
    )

    assert rapport.reussi
    assert [c.id for c in rapport.controles] == list(IdControle)
    assert all(c.statut == Statut.OK for c in rapport.controles)
    donnees = rapport.model_dump(mode="json")
    assert donnees["reussi"] is True
    assert donnees["controles"][0] == {"id": "compilation", "statut": "ok", "details": []}
    assert RapportVerification.model_validate(donnees) == rapport


def test_le_rapport_d_un_echec_garde_les_details_localises_apres_serialisation():
    lettre = LETTRE_OK.replace("\\input{template}", "\\def\\nom{x}\n\\input{template}")

    rapport = verifier(lettre=lettre)

    assert not rapport.reussi
    donnees = rapport.model_dump(mode="json")
    macros = next(c for c in donnees["controles"] if c["id"] == "macros_autorisees")
    assert macros["statut"] == "echec"
    assert macros["details"][0]["document"] == "lettre"
    assert macros["details"][0]["macro"] == "nom"
    assert "\\nom" in macros["details"][0]["message"]
