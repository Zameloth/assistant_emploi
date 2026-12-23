"""Vérifications déterministes de rédaction (#57) : le seam est `verifier_redaction`.

Les sorties de l'agent sont synthétiques (persona « Camille Martin ») ; les templates du
persona ne sont jamais contrôlés, seulement le texte que l'agent y injecte.
"""

import shutil
from pathlib import Path

import pytest

from assistant_emploi.depot.compilation import ConfigCompilation, ResultatCompilation
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import TemplateLettre, load_fiches_projet
from assistant_emploi.redaction import (
    CheckId,
    CheckStatus,
    Citation,
    ConfigVerification,
    EntreeVerification,
    OffreVisee,
    RapportVerification,
    TexteLibre,
    termes_pas_d_experience,
    verifier_redaction,
)
from assistant_emploi.redaction.verifications import verifier_texte_libre

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"

OFFRE = OffreVisee(
    entreprise="Lumen Analytics",
    intitule="Data Scientist junior",
    langue="fr",
    contrat="cdi",
)

MOTIVATION = (
    "Dans mon stage, j'ai comparé deux modèles pour repérer des pannes sur des capteurs, puis "
    "j'ai choisi celui qui retrouvait le plus de pannes réelles sans multiplier les fausses "
    "alertes. Cette démarche m'a appris à écrire d'abord ce que l'on veut mesurer, puis à "
    "construire un jeu de cas à la main avant de toucher au modèle. Dans un projet personnel, "
    "j'ai appliqué la même méthode à un assistant de recherche documentaire : soixante "
    "questions écrites une à une, avec la section attendue, m'ont permis de voir qu'un "
    "changement de découpage améliorait vraiment les résultats. Votre équipe prévoit la "
    "demande de magasins très différents, et je comprends que l'enjeu soit de savoir de "
    "combien un modèle se trompe, et pas seulement s'il se trompe. C'est exactement le type "
    "de question que je voudrais traiter avec vous, en partant des cas où les prévisions ont "
    "le plus déçu, pour décider ensuite quelles variables ajouter. Je viens d'un master en "
    "science des données, j'écris du Python testé, et j'aime expliquer un résultat à des "
    "collègues qui ne sont pas statisticiens. Je prends volontiers le temps de documenter "
    "mes choix."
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


TERMES = ["Spark", "management d'équipe"]
FICHES = load_fiches_projet(PERSONA / "projets")


def verifier(*, lettre: str = LETTRE_OK, cv: str = CV_OK, **entree):
    """Lance les vérifications ; sans `compilations`, la compilation n'est pas évaluée."""
    parametres = {
        "offre": OFFRE,
        "lettre_tex": lettre,
        "cv_tex": cv,
        "termes_interdits": TERMES,
    } | entree
    return verifier_redaction(EntreeVerification(**parametres))


def check(rapport, identifiant: CheckId):
    return next(c for c in rapport.checks if c.id == identifiant)


def test_des_sorties_conformes_passent_le_controle_des_macros():
    rapport = verifier()

    assert check(rapport, CheckId.MACROS_AUTORISEES).status == CheckStatus.OK


def test_une_macro_hors_perimetre_fait_echouer_le_controle_des_macros():
    lettre = LETTRE_OK.replace("\\input{template}", "\\def\\nom{Quelqu'un}\n\\input{template}")

    c = check(verifier(lettre=lettre), CheckId.MACROS_AUTORISEES)

    assert c.status == CheckStatus.ECHEC
    assert c.details[0].code == "macro_interdite"
    assert c.details[0].document == "lettre"
    assert c.details[0].macro == "nom"


def _avec_surcharge(nom: str) -> str:
    return LETTRE_OK.replace(
        "\\input{template}", f"\\def\\{nom}{{Un autre texte.}}\n\\input{{template}}"
    )


def test_une_surcharge_sans_justification_echoue_et_avec_justification_passe():
    lettre = _avec_surcharge("accroche")

    sans = check(verifier(lettre=lettre), CheckId.MACROS_AUTORISEES)
    avec = check(
        verifier(lettre=lettre, justifications={"accroche": "L'offre cite un fait précis."}),
        CheckId.MACROS_AUTORISEES,
    )

    assert sans.status == CheckStatus.ECHEC
    assert sans.details[0].code == "justification_manquante"
    assert sans.details[0].macro == "accroche"
    assert avec.status == CheckStatus.OK


def test_une_surcharge_acceptee_par_theo_vaut_justification():
    lettre = _avec_surcharge("conclusion")

    acceptee = check(
        verifier(lettre=lettre, decisions_surcharges={"conclusion": "acceptee"}),
        CheckId.MACROS_AUTORISEES,
    )
    sans_decision = check(verifier(lettre=lettre), CheckId.MACROS_AUTORISEES)
    autre_macro = check(
        verifier(lettre=lettre, decisions_surcharges={"valeur": "acceptee"}),
        CheckId.MACROS_AUTORISEES,
    )

    assert acceptee.status == CheckStatus.OK
    assert sans_decision.status == CheckStatus.ECHEC
    assert autre_macro.status == CheckStatus.ECHEC


def test_une_surcharge_refusee_ne_vaut_pas_justification():
    c = check(
        verifier(lettre=_avec_surcharge("valeur"), decisions_surcharges={"valeur": "refusee"}),
        CheckId.MACROS_AUTORISEES,
    )

    assert c.status == CheckStatus.ECHEC


def test_une_justification_vide_ne_compte_pas():
    c = check(
        verifier(lettre=_avec_surcharge("valeur"), justifications={"valeur": "  "}),
        CheckId.MACROS_AUTORISEES,
    )

    assert c.status == CheckStatus.ECHEC


def test_conclusion_est_surchargee_d_office_quand_le_contrat_n_est_pas_un_cdi():
    lettre = _avec_surcharge("conclusion")
    cdd = OFFRE.model_copy(update={"contrat": "cdd"})
    cdi = OFFRE.model_copy(update={"contrat": "cdi"})

    assert check(verifier(lettre=lettre, offre=cdd), CheckId.MACROS_AUTORISEES).status == (
        CheckStatus.OK
    )
    assert check(verifier(lettre=lettre, offre=cdi), CheckId.MACROS_AUTORISEES).status == (
        CheckStatus.ECHEC
    )


def test_la_variante_cv_ne_peut_definir_que_son_titre_son_accroche_et_son_contenu():
    cv = CV_OK.replace("\\input{cv_main}", "\\def\\email{x@example.com}\n\\input{cv_main}")

    c = check(verifier(cv=cv), CheckId.MACROS_AUTORISEES)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].document, c.details[0].macro) == ("cv", "email")


def test_du_contenu_hors_definition_de_macro_est_refuse():
    lettre = LETTRE_OK.replace("\\input{template}", "Bonjour\n\\input{template}")

    c = check(verifier(lettre=lettre), CheckId.MACROS_AUTORISEES)

    assert c.status == CheckStatus.ECHEC
    assert c.details[0].code == "contenu_hors_macro"


def test_une_macro_obligatoire_absente_echoue():
    lettre = LETTRE_OK.replace("\\def\\motivation{" + MOTIVATION + "}\n", "")
    cv = CV_OK.replace("\\def\\jobtitle{Data Scientist junior}\n", "")

    details = check(verifier(lettre=lettre, cv=cv), CheckId.MACROS_AUTORISEES).details

    assert {(d.code, d.document, d.macro) for d in details} == {
        ("macro_obligatoire_absente", "lettre", "motivation"),
        ("macro_obligatoire_absente", "cv", "jobtitle"),
    }


def test_les_macros_en_commentaire_ou_dans_une_accolade_ne_comptent_pas():
    lettre = LETTRE_OK.replace(
        "\\input{template}",
        "% \\def\\nom{x}\n\\def\\recruteur{M. \\textbf{X} {Y}}\n\\input{template}",
    )

    assert check(verifier(lettre=lettre), CheckId.MACROS_AUTORISEES).status == CheckStatus.OK


def _lettre_avec_motivation(texte: str) -> str:
    return LETTRE_OK.replace(MOTIVATION, texte)


@pytest.mark.parametrize("tiret", ["—", "---", "–", "--"])
def test_un_tiret_d_incise_dans_la_lettre_echoue(tiret):
    lettre = _lettre_avec_motivation(
        f"{MOTIVATION} Cette mesure {tiret} faite à la main {tiret} compte."
    )

    c = check(verifier(lettre=lettre), CheckId.TIRETS)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].document, c.details[0].macro) == ("lettre", "motivation")


def test_un_tiret_d_incise_dans_l_accroche_du_cv_echoue():
    cv = CV_OK.replace("junior, je", "junior — je")

    c = check(verifier(cv=cv), CheckId.TIRETS)

    assert (c.status, c.details[0].document, c.details[0].macro) == (
        CheckStatus.ECHEC,
        "cv",
        "cvaccroche",
    )


def test_un_jeton_de_pseudonymisation_reste_dans_la_lettre_echoue():
    """Le modèle a inventé ou abîmé un jeton : le démasquage ne l'a pas remplacé (#120)."""
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Signé [[RECRUTEUR]], pour [[ NOM ]].")

    c = check(verifier(lettre=lettre), CheckId.JETONS)

    assert c.status == CheckStatus.ECHEC
    assert [d.extrait for d in c.details] == ["[[RECRUTEUR]]", "[[ NOM ]]"]
    assert (c.details[0].document, c.details[0].macro) == ("lettre", "motivation")


def test_une_lettre_sans_jeton_passe():
    assert check(verifier(), CheckId.JETONS).status == CheckStatus.OK


@pytest.mark.parametrize("intervalle", ["2024--2026", "2024–2026", "2024 -- 2026"])
def test_un_intervalle_n_est_pas_un_tiret_d_incise(intervalle):
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Mon stage a duré {intervalle}.")

    assert check(verifier(lettre=lettre), CheckId.TIRETS).status == CheckStatus.OK


def test_le_trait_d_union_n_est_pas_un_tiret():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Un rapport quotidien, c'est-à-dire fiable.")

    assert check(verifier(lettre=lettre), CheckId.TIRETS).status == CheckStatus.OK


@pytest.mark.parametrize("environnement", ["itemize", "enumerate"])
def test_un_environnement_de_liste_echoue(environnement):
    corps = f"\\begin{{{environnement}}}\\item Un\\item Deux\\end{{{environnement}}}"
    lettre = _lettre_avec_motivation(f"{MOTIVATION} {corps}")

    c = check(verifier(lettre=lettre), CheckId.LISTES)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].document, c.details[0].macro) == ("lettre", "motivation")


@pytest.mark.parametrize("puce", ["-", "•", "*"])
def test_une_ligne_qui_commence_par_une_puce_echoue(puce):
    lettre = _lettre_avec_motivation(f"{MOTIVATION}\n  {puce} un point isolé\n")

    c = check(verifier(lettre=lettre), CheckId.LISTES)

    assert c.status == CheckStatus.ECHEC
    assert c.details[0].code == "puce"


def test_une_prose_sans_liste_passe():
    assert check(verifier(), CheckId.LISTES).status == CheckStatus.OK


def test_les_listes_des_contenus_et_templates_ne_sont_pas_controlees():
    # fr_content.tex et template.tex du persona contiennent des itemize : la Variante CV
    # écrite par l'agent ne les contient pas, et seul son texte est contrôlé.
    assert "itemize" in (PERSONA / "cv" / "fr_content.tex").read_text(encoding="utf-8")
    assert check(verifier(), CheckId.LISTES).status == CheckStatus.OK


def test_la_liste_pas_d_experience_se_lit_dans_le_claude_md_du_depot():
    claude_md = (PERSONA / "CLAUDE.md").read_text(encoding="utf-8")

    assert termes_pas_d_experience(claude_md) == [
        "Kubernetes",
        "entraînement distribué multi-GPU",
        "Spark",
        "management d'équipe",
    ]


def test_la_liste_pas_d_experience_se_lit_aussi_dans_une_section_a_une_puce_par_terme():
    claude_md = (
        "# Règles\n\n## Pas d'expérience\n\n- Spark\n- management d'équipe\n\n## Autre\n- x\n"
    )

    assert termes_pas_d_experience(claude_md) == ["Spark", "management d'équipe"]


@pytest.mark.parametrize(
    "puce",
    [
        "- **Pas d'expérience (hors stage)** : Spark, management d'équipe. Phrase, avec virgule.",
        "* **PAS D’EXPERIENCE** : Spark, management d'équipe. Pas un terme (a, b).",
        "- **Pas d'expérience :** Spark, management d'équipe.",
    ],
)
def test_la_puce_en_gras_est_reconnue_a_tout_niveau_de_titre_et_la_phrase_explicative_ignoree(puce):
    claude_md = f"#### Détails\n\n- **Autre** : a, b.\n{puce}\n- **Suite** : c.\n"

    assert termes_pas_d_experience(claude_md) == ["Spark", "management d'équipe"]


def test_une_liste_introuvable_est_vide_et_le_controle_n_est_alors_pas_evalue():
    assert termes_pas_d_experience("# Rien à voir\n\n- une puce\n") == []

    c = check(verifier(termes_interdits=[]), CheckId.TERMES_INTERDITS)

    assert (c.status, c.details[0].code) == (CheckStatus.NON_EVALUE, "liste_vide")


def test_un_terme_de_la_liste_pas_d_experience_fait_echouer_le_check():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} J'ai aussi pratiqué {{SPARK}} en stage.")
    lettre = lettre.replace("{SPARK}", "\\textbf{spark}")

    c = check(verifier(lettre=lettre, termes_interdits=TERMES), CheckId.TERMES_INTERDITS)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("terme_interdit", "motivation")
    assert "Spark" in c.details[0].message


def test_le_terme_est_cherche_sans_tenir_compte_des_accents_ni_de_la_casse_dans_le_cv():
    cv = CV_OK.replace("je les évalue", "je pratique le MANAGEMENT D’EQUIPE")

    c = check(verifier(cv=cv, termes_interdits=TERMES), CheckId.TERMES_INTERDITS)

    assert (c.status, c.details[0].document) == (CheckStatus.ECHEC, "cv")


def test_un_mot_qui_contient_seulement_le_terme_ne_declenche_pas():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Le sparkline de la page est lisible.")

    c = check(verifier(lettre=lettre, termes_interdits=TERMES), CheckId.TERMES_INTERDITS)

    assert c.status == CheckStatus.OK


def test_sans_terme_interdit_dans_le_texte_le_controle_passe():
    c = check(verifier(termes_interdits=TERMES), CheckId.TERMES_INTERDITS)

    assert c.status == CheckStatus.OK


PASSAGE = "L'autoencodeur retient : rappel de 0,82 sur les pannes étiquetées, contre 0,61"


def test_une_citation_mot_pour_mot_d_une_fiche_existante_passe():
    citations = [Citation(fiche_id="detection_anomalies_capteurs", passage=PASSAGE)]

    c = check(verifier(citations=citations, fiches=FICHES), CheckId.FICHES_CITEES)

    assert c.status == CheckStatus.OK


def test_un_fiche_id_inconnu_echoue():
    citations = [Citation(fiche_id="projet_imaginaire", passage=PASSAGE)]

    c = check(verifier(citations=citations, fiches=FICHES), CheckId.FICHES_CITEES)

    assert c.status == CheckStatus.ECHEC
    assert c.details[0].code == "fiche_inconnue"
    assert (c.details[0].fiche_id, c.details[0].passage) == ("projet_imaginaire", PASSAGE)


def test_un_passage_reformule_echoue():
    citations = [
        Citation(
            fiche_id="detection_anomalies_capteurs",
            passage="L'autoencodeur atteint un rappel de 0,82 sur les pannes.",
        )
    ]

    c = check(verifier(citations=citations, fiches=FICHES), CheckId.FICHES_CITEES)

    assert c.status == CheckStatus.ECHEC
    assert c.details[0].code == "passage_introuvable"
    assert c.details[0].fiche_id == "detection_anomalies_capteurs"
    assert c.details[0].passage.startswith("L'autoencodeur atteint")


def test_un_passage_cite_dans_la_mauvaise_fiche_echoue():
    citations = [Citation(fiche_id="assistant_recherche_documentaire", passage=PASSAGE)]

    c = check(verifier(citations=citations, fiches=FICHES), CheckId.FICHES_CITEES)

    assert c.status == CheckStatus.ECHEC
    assert c.details[0].code == "passage_introuvable"


def _avec_entreprise_et_poste(entreprise: str, poste: str) -> str:
    return LETTRE_OK.replace("Lumen Analytics}", entreprise + "}").replace(
        "Data Scientist junior}", poste + "}"
    )


def test_entreprise_et_poste_identiques_a_l_offre_passent():
    assert check(verifier(), CheckId.ENTREPRISE_POSTE).status == CheckStatus.OK


def test_le_poste_feminise_ou_avec_mention_de_genre_reste_coherent():
    offre = OFFRE.model_copy(update={"intitule": "Ingénieur Machine Learning junior (H/F)"})
    lettre = _avec_entreprise_et_poste("lumen analytics", "Ingénieure Machine Learning junior")

    assert check(verifier(lettre=lettre, offre=offre), CheckId.ENTREPRISE_POSTE).status == (
        CheckStatus.OK
    )


def test_une_entreprise_differente_de_l_offre_echoue():
    lettre = _avec_entreprise_et_poste("Atelier Quantique", "Data Scientist junior")

    c = check(verifier(lettre=lettre), CheckId.ENTREPRISE_POSTE)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("entreprise_incoherente", "entreprise")


def test_une_offre_sans_entreprise_connue_saute_la_verification_de_l_entreprise_seule():
    sans_entreprise = OFFRE.model_copy(update={"entreprise": ""})
    lettre = _avec_entreprise_et_poste("Atelier Quantique", "Data Scientist junior")
    mauvais_poste = _avec_entreprise_et_poste("Atelier Quantique", "Responsable marketing")

    ok = check(verifier(lettre=lettre, offre=sans_entreprise), CheckId.ENTREPRISE_POSTE)
    echec = check(verifier(lettre=mauvais_poste, offre=sans_entreprise), CheckId.ENTREPRISE_POSTE)

    assert ok.status == CheckStatus.OK  # l'entreprise écrite par l'agent n'a rien à contredire
    assert [d.code for d in echec.details] == ["poste_incoherent"]  # le poste reste vérifié


@pytest.mark.parametrize(
    "remplacement", ["inconnue", "Inconnue", "Entreprise INCONNUE", "inconnué", ""]
)
def test_une_offre_sans_entreprise_connue_refuse_une_valeur_de_remplacement(remplacement):
    sans_entreprise = OFFRE.model_copy(update={"entreprise": ""})
    lettre = _avec_entreprise_et_poste(remplacement, "Data Scientist junior")

    c = check(verifier(lettre=lettre, offre=sans_entreprise), CheckId.ENTREPRISE_POSTE)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("entreprise_incoherente", "entreprise")


def test_un_poste_different_de_l_offre_echoue():
    lettre = _avec_entreprise_et_poste("Lumen Analytics", "Responsable marketing")

    c = check(verifier(lettre=lettre), CheckId.ENTREPRISE_POSTE)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].macro) == ("poste_incoherent", "poste")


def test_le_seuil_de_similarite_du_poste_est_configurable():
    lettre = _avec_entreprise_et_poste("Lumen Analytics", "Data Scientist senior")
    entree = EntreeVerification(offre=OFFRE, lettre_tex=lettre, cv_tex=CV_OK)

    souple = verifier_redaction(entree, ConfigVerification(similarite_poste=0.6))
    strict = verifier_redaction(entree, ConfigVerification(similarite_poste=0.99))

    assert check(souple, CheckId.ENTREPRISE_POSTE).status == CheckStatus.OK
    assert check(strict, CheckId.ENTREPRISE_POSTE).status == CheckStatus.ECHEC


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
    assert check(verifier(), CheckId.LANGUE).status == CheckStatus.OK


def test_une_lettre_en_anglais_pour_une_offre_en_francais_echoue():
    lettre = _lettre_avec_motivation(MOTIVATION_EN)

    c = check(verifier(lettre=lettre), CheckId.LANGUE)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].document, c.details[0].macro) == (
        "langue_differente",
        "lettre",
        "motivation",
    )


def test_un_cv_en_francais_pour_une_offre_en_anglais_echoue():
    offre = OFFRE.model_copy(update={"langue": "en"})
    lettre = _lettre_avec_motivation(MOTIVATION_EN)

    c = check(verifier(lettre=lettre, cv=CV_OK, offre=offre), CheckId.LANGUE)

    assert [(d.document, d.macro) for d in c.details] == [("cv", "cvaccroche")]
    assert check(verifier(lettre=lettre, cv=CV_EN, offre=offre), CheckId.LANGUE).status == (
        CheckStatus.OK
    )


def test_la_langue_de_l_offre_est_deduite_de_son_texte_si_elle_n_est_pas_donnee():
    annonce = (PERSONA / "Candidatures" / "Lumen-Analytics_2026-10-14" / "annonce.md").read_text(
        encoding="utf-8"
    )
    offre = OFFRE.model_copy(update={"langue": None, "texte": annonce})

    assert check(verifier(offre=offre), CheckId.LANGUE).status == CheckStatus.OK
    lettre = _lettre_avec_motivation(MOTIVATION_EN)
    assert check(verifier(lettre=lettre, offre=offre), CheckId.LANGUE).status == CheckStatus.ECHEC


def test_sans_langue_ni_texte_d_offre_le_controle_n_est_pas_evalue():
    offre = OFFRE.model_copy(update={"langue": None})

    assert check(verifier(offre=offre), CheckId.LANGUE).status == CheckStatus.NON_EVALUE


def test_une_motivation_dans_la_fourchette_passe():
    assert check(verifier(), CheckId.LONGUEUR_MOTIVATION).status == CheckStatus.OK


def test_une_motivation_trop_courte_ou_trop_longue_echoue():
    courte = _lettre_avec_motivation("Je suis motivée par votre offre.")
    longue = _lettre_avec_motivation(" ".join(["mot"] * 400))

    c_courte = check(verifier(lettre=courte), CheckId.LONGUEUR_MOTIVATION)
    c_longue = check(verifier(lettre=longue), CheckId.LONGUEUR_MOTIVATION)

    assert (c_courte.status, c_courte.details[0].code) == (
        CheckStatus.ECHEC,
        "motivation_trop_courte",
    )
    assert (c_longue.status, c_longue.details[0].code) == (
        CheckStatus.ECHEC,
        "motivation_trop_longue",
    )
    assert c_longue.details[0].macro == "motivation"


def test_la_fourchette_de_longueur_est_configurable():
    entree = EntreeVerification(offre=OFFRE, lettre_tex=LETTRE_OK, cv_tex=CV_OK)

    etroite = verifier_redaction(
        entree, ConfigVerification(motivation_mots_min=5, motivation_mots_max=10)
    )

    assert check(etroite, CheckId.LONGUEUR_MOTIVATION).status == CheckStatus.ECHEC


def test_une_motivation_realiste_est_dans_la_fourchette_par_defaut():
    assert 180 <= len(MOTIVATION.split()) <= 200
    assert check(verifier(), CheckId.LONGUEUR_MOTIVATION).status == CheckStatus.OK


def test_les_commandes_et_espaces_insecables_latex_ne_changent_pas_le_compte_des_mots():
    # 70 mots reliés deux à deux par « ~ » : 35 jetons séparés par des espaces seulement
    lettre = _lettre_avec_motivation("\\textbf{a}~b " * 35)

    assert check(verifier(lettre=lettre), CheckId.LONGUEUR_MOTIVATION).status == CheckStatus.OK


def test_sans_motivation_la_longueur_n_est_pas_evaluee():
    lettre = LETTRE_OK.replace("\\def\\motivation{" + MOTIVATION + "}\n", "")

    assert (
        check(verifier(lettre=lettre), CheckId.LONGUEUR_MOTIVATION).status == CheckStatus.NON_EVALUE
    )


def test_un_commentaire_ouvert_apres_un_saut_de_ligne_latex_est_ignore():
    # `\\%` : saut de ligne puis commentaire, dont l'accolade ouvrante ne doit rien avaler.
    lettre = LETTRE_OK.replace(
        "\\input{template}",
        "\\def\\recruteur{M. X\\\\% note \\textbf{\nsuite}\n\\input{template}",
    )

    rapport = verifier(lettre=lettre)

    assert check(rapport, CheckId.MACROS_AUTORISEES).status == CheckStatus.OK
    assert check(rapport, CheckId.ENTREPRISE_POSTE).status == CheckStatus.OK


def test_un_pourcent_litteral_n_ouvre_pas_de_commentaire():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Le rappel passe de 61\\% à 82\\%. — fin")

    c = check(verifier(lettre=lettre), CheckId.TIRETS)

    assert c.status == CheckStatus.ECHEC


def test_une_ligne_qui_commence_par_un_tiret_d_incise_n_est_signalee_que_par_les_tirets():
    lettre = _lettre_avec_motivation(f"{MOTIVATION}\n--- et la suite\n")

    rapport = verifier(lettre=lettre)

    assert check(rapport, CheckId.TIRETS).status == CheckStatus.ECHEC
    assert check(rapport, CheckId.LISTES).status == CheckStatus.OK


@pytest.mark.parametrize(
    ("attendue", "ecrite"),
    [
        ("Lumen", "Lumen.com"),
        ("Lumen", "Lumen Analytics"),
        ("Lumen Analytics SAS", "Lumen Analytics"),
        ("Lumen Analytics France", "Lumen Analytics"),
        ("Lumen Analytics", "LUMEN ANALYTICS"),
    ],
)
def test_le_nom_d_entreprise_peut_gagner_une_filiale_ou_perdre_une_forme_juridique(
    attendue, ecrite
):
    offre = OFFRE.model_copy(update={"entreprise": attendue})
    lettre = _avec_entreprise_et_poste(ecrite, "Data Scientist junior")

    assert check(verifier(lettre=lettre, offre=offre), CheckId.ENTREPRISE_POSTE).status == (
        CheckStatus.OK
    )


@pytest.mark.parametrize("ecrite", ["Lumen Labs", "Atelier Quantique", "Analytics"])
def test_un_nom_d_entreprise_qui_n_inclut_pas_celui_de_l_offre_echoue(ecrite):
    offre = OFFRE.model_copy(update={"entreprise": "Lumen Analytics"})
    lettre = _avec_entreprise_et_poste(ecrite, "Data Scientist junior")

    c = check(verifier(lettre=lettre, offre=offre), CheckId.ENTREPRISE_POSTE)

    assert (c.status, c.details[0].code) == (CheckStatus.ECHEC, "entreprise_incoherente")


# --- textes libres ------------------------------------------------------------------------------

LETTRE_LIBRE = "Madame, Monsieur, je vous écris pour le poste de data scientist chez vous."


def _libre(texte: str) -> list[TexteLibre]:
    return [TexteLibre(nom="lettre.txt", texte=texte)]


def test_un_texte_libre_conforme_passe_toutes_les_verifications_de_style():
    rapport = verifier(textes_libres=_libre(LETTRE_LIBRE))

    for identifiant in (CheckId.TIRETS, CheckId.LISTES, CheckId.TERMES_INTERDITS, CheckId.LANGUE):
        assert check(rapport, identifiant).status == CheckStatus.OK


@pytest.mark.parametrize(
    ("texte", "identifiant", "code"),
    [
        (f"{LETTRE_LIBRE} Un cas, rare — mais réel.", CheckId.TIRETS, "tiret_d_incise"),
        (f"{LETTRE_LIBRE}\n- premier point\n", CheckId.LISTES, "puce"),
        (f"{LETTRE_LIBRE} J'ai fait du Spark.", CheckId.TERMES_INTERDITS, "terme_interdit"),
        (
            "Dear Sir or Madam, I am writing to apply for the data scientist role in your team.",
            CheckId.LANGUE,
            "langue_differente",
        ),
    ],
)
def test_un_texte_libre_est_soumis_aux_memes_garde_fous_et_localise_dans_le_rapport(
    texte, identifiant, code
):
    c = check(verifier(textes_libres=_libre(texte)), identifiant)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].document, c.details[0].texte_libre) == (
        code,
        "texte_libre",
        "lettre.txt",
    )
    assert c.details[0].macro is None


# --- jugement des résultats de compilation (le service Dépôt compile) --------------------------


def _resultats(lettre: ResultatCompilation, cv: ResultatCompilation):
    return verifier(compilations=[lettre, cv])


def _ok(document, pages=1):
    return ResultatCompilation(document=document, reussie=True, pages=pages)


def test_des_compilations_reussies_sur_une_page_passent():
    rapport = _resultats(_ok("lettre"), _ok("cv"))

    assert check(rapport, CheckId.COMPILATION).status == CheckStatus.OK
    assert check(rapport, CheckId.UNE_PAGE).status == CheckStatus.OK


def test_sans_resultat_de_compilation_les_deux_verifications_ne_sont_pas_evaluees():
    rapport = verifier()

    assert check(rapport, CheckId.COMPILATION).status == CheckStatus.NON_EVALUE
    assert check(rapport, CheckId.UNE_PAGE).status == CheckStatus.NON_EVALUE
    assert not rapport.reussi


def test_une_compilation_en_echec_est_localisee_et_la_page_n_est_pas_evaluee():
    echec = ResultatCompilation(
        document="lettre", reussie=False, erreur="! Undefined control sequence."
    )

    rapport = _resultats(echec, _ok("cv"))

    c = check(rapport, CheckId.COMPILATION)
    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].document) == ("compilation_echouee", "lettre")
    assert c.details[0].extrait == "! Undefined control sequence."
    assert check(rapport, CheckId.UNE_PAGE).status == CheckStatus.NON_EVALUE


def test_un_document_de_plusieurs_pages_fait_echouer_la_verification_une_page():
    c = check(_resultats(_ok("lettre"), _ok("cv", pages=2)), CheckId.UNE_PAGE)

    assert c.status == CheckStatus.ECHEC
    assert (c.details[0].code, c.details[0].document) == ("pages_en_trop", "cv")
    assert "2" in c.details[0].message


# --- rapport -------------------------------------------------------------------------------------


def test_le_rapport_complet_d_une_redaction_conforme_est_reussi_et_serialisable():
    entree = EntreeVerification(
        offre=OFFRE,
        lettre_tex=LETTRE_OK,
        cv_tex=CV_OK,
        citations=[Citation(fiche_id="detection_anomalies_capteurs", passage=PASSAGE)],
        fiches=FICHES,
        termes_interdits=termes_pas_d_experience((PERSONA / "CLAUDE.md").read_text("utf-8")),
        textes_libres=_libre(LETTRE_LIBRE),
        compilations=[_ok("lettre"), _ok("cv")],
    )

    rapport = verifier_redaction(entree)

    assert rapport.reussi
    # `longueur_reponse` ne vaut que pour les Réponses de formulaire (#62).
    assert [c.id for c in rapport.checks] == [c for c in CheckId if c != CheckId.LONGUEUR_REPONSE]
    assert all(c.status == CheckStatus.OK for c in rapport.checks)
    donnees = rapport.model_dump(mode="json")
    assert donnees["reussi"] is True
    assert donnees["checks"][0] == {"id": "compilation", "status": "ok", "details": []}
    assert RapportVerification.model_validate(donnees) == rapport


def test_le_rapport_d_un_echec_garde_les_details_localises_apres_serialisation():
    lettre = LETTRE_OK.replace("\\input{template}", "\\def\\nom{x}\n\\input{template}")

    rapport = verifier(lettre=lettre)

    assert not rapport.reussi
    donnees = rapport.model_dump(mode="json")
    macros = next(c for c in donnees["checks"] if c["id"] == "macros_autorisees")
    assert macros["status"] == "echec"
    assert macros["details"][0]["document"] == "lettre"
    assert macros["details"][0]["macro"] == "nom"
    assert "\\nom" in macros["details"][0]["message"]


def test_les_citations_en_echec_portent_fiche_id_et_passage_dans_le_json():
    citations = [Citation(fiche_id="projet_imaginaire", passage=PASSAGE)]

    donnees = verifier(citations=citations, fiches=FICHES).model_dump(mode="json")

    fiches = next(c for c in donnees["checks"] if c["id"] == "fiches_citees")
    assert fiches["details"][0]["fiche_id"] == "projet_imaginaire"
    assert fiches["details"][0]["passage"] == PASSAGE


def test_une_citation_ignore_le_markdown_en_ligne_de_la_fiche():
    # la Fiche écrit « **Cadre** : stage de fin d'études… » ; la rédaction cite le texte lu
    citations = [
        Citation(fiche_id="detection_anomalies_capteurs", passage="Cadre : stage de fin d'études")
    ]

    c = check(verifier(citations=citations, fiches=FICHES), CheckId.FICHES_CITEES)

    assert c.status == CheckStatus.OK


@pytest.mark.tex
@pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")
def test_le_service_depot_compile_et_la_verification_juge_le_resultat_de_bout_en_bout(tmp_path):
    depot = depot_factice(
        PERSONA,
        tmp_path,
        compilation=ConfigCompilation(chemins_tex=(RACINE / "tests" / "tex",)),
    )
    entree = EntreeVerification(
        offre=OFFRE,
        lettre_tex=LETTRE_OK,
        cv_tex=CV_OK,
        termes_interdits=TERMES,
        compilations=depot.compiler(LETTRE_OK, CV_OK),
    )

    rapport = verifier_redaction(entree)

    assert rapport.reussi, rapport.model_dump_json(indent=1)


# --- \conclusion hors CDI et template de lettre ------------------------------------------------

CONCLUSION = "\\def\\conclusion{Je serais heureuse d'échanger sur ce CDD de six mois.}\n"
TEMPLATE_FR = TemplateLettre(nom="template", langue="fr", lit_conclusion=True)
TEMPLATE_SANS_CONCLUSION = TemplateLettre(nom="template", langue="fr", lit_conclusion=False)
CDD = OFFRE.model_copy(update={"contrat": "cdd"})


def test_une_offre_hors_cdi_sans_conclusion_surchargee_echoue():
    c = check(verifier(offre=CDD, template_lettre=TEMPLATE_FR), CheckId.CONCLUSION)

    assert c.status == CheckStatus.ECHEC
    assert [(d.code, d.macro) for d in c.details] == [("conclusion_non_adaptee", "conclusion")]


def test_une_offre_hors_cdi_avec_conclusion_surchargee_passe_et_un_cdi_n_exige_rien():
    lettre = LETTRE_OK.replace("\\input", CONCLUSION + "\\input")

    hors_cdi = check(
        verifier(lettre=lettre, offre=CDD, template_lettre=TEMPLATE_FR), CheckId.CONCLUSION
    )
    cdi = check(verifier(template_lettre=TEMPLATE_FR), CheckId.CONCLUSION)
    contrat_inconnu = check(
        verifier(offre=OFFRE.model_copy(update={"contrat": None})), CheckId.CONCLUSION
    )

    assert [hors_cdi.status, cdi.status, contrat_inconnu.status] == [CheckStatus.OK] * 3


def test_une_conclusion_surchargee_dans_un_template_qui_ne_la_lit_pas_echoue():
    lettre = LETTRE_OK.replace("\\input", CONCLUSION + "\\input")

    c = check(
        verifier(lettre=lettre, offre=CDD, template_lettre=TEMPLATE_SANS_CONCLUSION),
        CheckId.CONCLUSION,
    )

    assert c.status == CheckStatus.ECHEC
    assert [d.code for d in c.details] == ["template_sans_conclusion"]


def test_une_lettre_anglaise_dans_le_template_francais_est_signalee_sans_bloquer():
    offre = OFFRE.model_copy(update={"langue": "en"})

    rapport = verifier(offre=offre, template_lettre=TEMPLATE_FR)
    francais = verifier(template_lettre=TEMPLATE_FR)

    assert [(a.code, a.document) for a in rapport.avertissements] == [
        ("template_d_une_autre_langue", "lettre")
    ]
    assert "français" in rapport.avertissements[0].message
    assert francais.avertissements == []
    assert CheckId.CONCLUSION in {c.id for c in rapport.checks}


@pytest.mark.parametrize("macro", ["accroche", "valeur", "conclusion"])
def test_une_lettre_d_une_autre_langue_que_le_template_justifie_d_office_ses_textes(macro):
    lettre = _avec_surcharge(macro)
    anglaise = OFFRE.model_copy(update={"langue": "en"})

    autre_langue = check(
        verifier(lettre=lettre, offre=anglaise, template_lettre=TEMPLATE_FR),
        CheckId.MACROS_AUTORISEES,
    )
    meme_langue = check(
        verifier(lettre=lettre, template_lettre=TEMPLATE_FR), CheckId.MACROS_AUTORISEES
    )

    assert autre_langue.status == CheckStatus.OK
    assert meme_langue.status == CheckStatus.ECHEC
    assert meme_langue.details[0].code == "justification_manquante"


# --- négation honnête (#86) ----------------------------------------------------------------


def _termes_interdits_de(rapport: RapportVerification):
    return check(rapport, CheckId.TERMES_INTERDITS)


def _rapport_libre(texte: str) -> RapportVerification:
    return verifier_texte_libre(
        TexteLibre(nom="reponse", texte=texte),
        offre=OFFRE,
        termes_interdits=TERMES,
    )


def test_une_negation_honnete_dans_le_dossier_est_un_avertissement_et_non_un_echec():
    lettre = _lettre_avec_motivation(f"{MOTIVATION} Je n'ai pas encore travaillé avec Spark.")

    rapport = verifier(lettre=lettre)

    assert _termes_interdits_de(rapport).status == CheckStatus.OK
    [avertissement] = rapport.avertissements
    assert (avertissement.code, avertissement.macro) == ("terme_en_negation", "motivation")
    assert avertissement.extrait == "Je n'ai pas encore travaillé avec Spark."
    assert "« Spark »" in avertissement.message


TERMES_PERSONA = termes_pas_d_experience((PERSONA / "CLAUDE.md").read_text("utf-8"))

NEGATIONS_HONNETES = [
    "Je n'ai pas encore travaillé avec Spark.",
    "Je n'ai jamais utilisé Spark.",
    "Je n'ai encore jamais utilisé Spark.",
    "Je ne connais pas encore Spark.",
    "Je ne maîtrise pas Spark.",
    "Je n'ai pas d'expérience en management d'équipe.",
    "Je n’ai pas d’expérience en management d’équipe.",
    "Je n'ai aucune expérience de Spark à ce jour.",
    "Aucune pratique de Spark à ce jour.",
    "Pas d'expérience de Spark.",
    "Je n'ai jamais déployé sur Kubernetes.",
    "Je n'ai pas eu l'occasion de travailler avec Spark.",
    "Je n'ai pas encore pratiqué l'entraînement distribué multi-GPU.",
    "Sans expérience de Spark, je compte sur ma pratique de pandas.",
    "I have not worked with Spark yet.",
    "I have not yet worked with Spark.",
    "I have not yet used Kubernetes.",
    "I haven't used Spark.",
    "I have never used Spark.",
    "I've never deployed on Kubernetes.",
    "I have no experience with Spark.",
    "No hands-on experience with Kubernetes yet.",
    "I don't have experience with Spark.",
    "I have not yet had the chance to use Spark.",
    "I do not know Spark yet.",
    "Je n'ai pas encore d'expérience pratique avec Kubernetes.",
    "Je n'ai pas encore utilisé Kubernetes dans un projet.",
    "Je n'ai jamais utilisé Kubernetes directement.",
    "I haven't had hands-on experience with Kubernetes yet.",
    "I have not yet worked with Kubernetes in a professional setting.",
    "I haven't used Kubernetes myself.",
]
"""Les négations d'expérience que la règle tolère (liste blanche de `occurrences_de_termes`)."""

AFFIRMATIONS_OU_NEGATIONS_DEGUISEES = [
    "J'utilise Spark au quotidien.",
    "I use Spark every day.",
    "Je ne suis pas seulement développeur, j'utilise Spark au quotidien.",
    "I am not only a developer, I use Spark daily.",
    "Spark, je ne l'ai jamais lâché.",
    "Je ne suis pas seulement un utilisateur de Spark.",
    "I don't only use Spark.",
    "Je n'ai jamais eu de doute, et je pratique Spark chaque jour.",
    "I have never been bored but I run Spark jobs daily.",
    "Je ne suis pas un expert Spark.",
    "Je n'ai pas hésité à utiliser Spark.",
    "Rien ne me plaît plus que Spark.",
    "Je ne compte plus les projets Spark.",
    "Not a day goes by without Spark.",
    "I can't wait to use Spark more.",
    "No one knows Spark better than me.",
    "Je n'ai jamais cessé d'utiliser Spark.",
    "Sans difficulté, Spark est mon outil.",
    "Sans difficulté Spark est devenu mon outil.",
    "Je n'ai aucun mal à utiliser Spark.",
    "Je ne peux pas me passer de Spark.",
    "Je ne me lasse pas de Spark.",
    "Je ne travaille plus sans Spark.",
    "Je ne suis pas étranger à Spark.",
    "Aucun secret pour moi dans Spark.",
    "Plus que jamais je mise sur Spark.",
    "J'ai fait un grand pas de plus avec Spark.",
    "Il est faux de dire que je n'ai jamais utilisé Spark.",
    "Je n'ai jamais utilisé Spark aussi intensément qu'en stage.",
    "Je n'ai jamais autant aimé Spark.",
    "Jamais je n'aurais cru autant apprécier Kubernetes.",
    "Je n'ai pas seulement lu sur Spark, je l'ai pratiqué.",
    "I never work without Spark.",
    "I couldn't live without Spark.",
    "I have not stopped using Spark.",
    "I am no stranger to Spark.",
    "I can't imagine a project without Kubernetes.",
    "Never a week without a Spark job.",
    "I have never used Spark more than in my internship.",
    "Who says I have never used Spark?",
    "I did not just read about Spark, I used it.",
    "I don't need anyone to teach me Spark.",
    "I have no trouble with Kubernetes.",
    "Not only Spark: I also use Kubernetes.",
    "Je n'ai jamais utilisé Spark ailleurs qu'en production.",
    "I have never used Spark only once.",
    "I have never worked with anything but Spark.",
    "Je n'ai jamais travaillé avec Spark sans succès.",
    "I have no experience with Spark: I have years of it.",
    "Je n'ai jamais utilisé Spark que pour des projets en production.",
    "Je n'ai jamais travaillé avec Spark que sur des clusters de 100 nœuds.",
    "I have not worked with Spark that much.",
    "I have not used Spark as much as I would like.",
    "I haven't used Spark as often as pandas.",
    "J'ai travaillé sans Spark.",
    "I built the pipeline without Spark.",
    "Je n'ai jamais utilisé Kubernetes ni Spark.",
]
"""Des affirmations franches ou déguisées en négation, et des négations qui ne disent pas un
manque d'expérience : toutes doivent échouer (le doute tombe côté échec)."""


def _rapport_persona(texte: str) -> RapportVerification:
    return verifier_texte_libre(
        TexteLibre(nom="reponse", texte=texte), offre=OFFRE, termes_interdits=TERMES_PERSONA
    )


@pytest.mark.parametrize("phrase", NEGATIONS_HONNETES)
def test_une_negation_honnete_d_experience_est_tolere_avec_un_avertissement(phrase):
    rapport = _rapport_persona(phrase)

    assert _termes_interdits_de(rapport).status == CheckStatus.OK
    assert [a.code for a in rapport.avertissements] == ["terme_en_negation"]


@pytest.mark.parametrize("phrase", AFFIRMATIONS_OU_NEGATIONS_DEGUISEES)
def test_une_mention_affirmative_ou_une_negation_qui_ne_dit_pas_un_manque_reste_un_echec(phrase):
    rapport = _rapport_persona(phrase)

    check_termes = _termes_interdits_de(rapport)
    assert check_termes.status == CheckStatus.ECHEC
    assert check_termes.details[0].code == "terme_interdit"
    assert not rapport.reussi


def test_un_terme_nie_une_fois_et_affirme_une_autre_fait_echouer_et_avertit():
    rapport = _rapport_libre("Je n'ai jamais utilisé Spark. Pourtant, Spark me plaît.")

    check_termes = _termes_interdits_de(rapport)
    assert check_termes.status == CheckStatus.ECHEC
    assert [d.code for d in check_termes.details] == ["terme_interdit"]
    assert [a.code for a in rapport.avertissements] == ["terme_en_negation"]


def test_la_negation_d_un_autre_terme_ne_couvre_pas_un_terme_affirme_dans_la_meme_phrase():
    rapport = _rapport_libre(
        "Je n'ai pas d'expérience en management d'équipe mais je pratique Spark."
    )

    assert [d.extrait for d in _termes_interdits_de(rapport).details] == ["Spark"]
    assert [a.extrait for a in rapport.avertissements] == [
        "Je n'ai pas d'expérience en management d'équipe mais je pratique Spark."
    ]


def test_la_negation_honnete_est_toleree_dans_le_cv_comme_dans_la_lettre():
    cv = CV_OK.replace("je les évalue", "je n'ai jamais pratiqué Spark")

    rapport = verifier(cv=cv)

    assert _termes_interdits_de(rapport).status == CheckStatus.OK
    assert [(a.code, a.document, a.macro) for a in rapport.avertissements] == [
        ("terme_en_negation", "cv", "cvaccroche")
    ]


def test_l_avertissement_montre_la_phrase_entiere_et_sa_cle_change_avec_le_texte():
    sobre = _rapport_persona("Je n'ai jamais utilisé Spark.")
    prolongee = _rapport_persona("Je n'ai jamais utilisé Spark, j'en ai la maîtrise complète.")
    entre_parentheses = _rapport_persona("Je n'ai jamais utilisé Spark (c'est faux : je l'adore).")

    [a], [b], [c] = (r.avertissements for r in (sobre, prolongee, entre_parentheses))

    assert b.extrait == "Je n'ai jamais utilisé Spark, j'en ai la maîtrise complète."
    assert c.extrait == "Je n'ai jamais utilisé Spark (c'est faux : je l'adore)."
    assert len({a.cle, b.cle, c.cle}) == 3
    assert a.cle == _rapport_persona("Je n'ai jamais utilisé Spark.").avertissements[0].cle


def test_la_cle_d_un_avertissement_change_quand_le_texte_autour_change():
    avant = _rapport_persona("Bonjour. Je n'ai jamais utilisé Spark.")
    apres = _rapport_persona("Bonjour à tous. Je n'ai jamais utilisé Spark.")

    assert avant.avertissements[0].extrait == apres.avertissements[0].extrait
    assert avant.avertissements[0].cle != apres.avertissements[0].cle
