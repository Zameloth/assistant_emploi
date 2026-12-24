"""Le pré-remplissage (#95), côté plan : quel adaptateur pour quelle URL, et quelles valeurs du
Dossier vont dans quels champs du formulaire. Le DOM réel est testé dans
`test_navigateur_remplissage.py`."""

import pytest

from assistant_emploi.navigateur.pre_remplissage import (
    ChampDuFormulaire,
    PreRemplissageRefuse,
    ReponseAPlacer,
    ValeursDuDossier,
    bilan,
    reconnaitre_ats,
)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/4000000001/apply/",
        "https://fr.indeed.com/viewjob?jk=abc",
        "https://smartapply.indeed.com/beta/indeedapply/form/questions/1",
        "https://www.hellowork.com/fr-fr/emplois/12345.html",
    ],
)
def test_le_pre_remplissage_est_refuse_sur_linkedin_indeed_et_hellowork(url):
    with pytest.raises(PreRemplissageRefuse, match="vue Envoi"):
        reconnaitre_ats(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io/pixelia/jobs/4000001",
        "https://job-boards.greenhouse.io/pixelia/jobs/4000001",
        "https://job-boards.eu.greenhouse.io/pixelia/jobs/4000001",
        "https://boards.greenhouse.io/embed/job_app?for=pixelia&token=4000001",
    ],
)
def test_greenhouse_est_reconnu_a_son_domaine(url):
    adaptateur = reconnaitre_ats(url)

    assert adaptateur is not None and adaptateur.nom == "greenhouse"


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.lever.co/pixelia/abc",
        "https://greenhouse.io.exemple.test/jobs/1",
        "https://pixelia.example/carrieres",
    ],
)
def test_une_page_d_un_autre_ats_n_a_pas_d_adaptateur(url):
    assert reconnaitre_ats(url) is None


def _champ(index, identifiant, libelle, sorte="texte", *, obligatoire=False, rempli=False):
    return ChampDuFormulaire(
        index=index,
        sorte=sorte,
        identifiant=identifiant,
        libelle=libelle,
        obligatoire=obligatoire,
        rempli=rempli,
    )


VALEURS = ValeursDuDossier(
    prenom="Camille",
    nom="Martin",
    email="camille@persona.example",
    telephone="+33 1 00 00 00 00",
    linkedin="https://www.linkedin.com/in/camille-persona",
    github="https://github.com/camille-persona",
    pretentions=48000,
    reponses=[
        ReponseAPlacer(
            question="Pourquoi souhaitez-vous rejoindre Pixelia ?",
            cle_ats="greenhouse:question_102",
            texte="Pour la qualité de vos produits de données.",
            validee=True,
        ),
        ReponseAPlacer(
            question="Quel est votre employeur actuel ?",
            cle_ats=None,
            texte="Lumen Analytics",
            validee=True,
        ),
        ReponseAPlacer(
            question="Décrivez un projet dont vous êtes fier.",
            cle_ats=None,
            texte="Un détecteur d'anomalies sur des capteurs.",
            validee=False,
        ),
    ],
    cv="/home/neko/Candidatures/Pixelia_2026-12-01/CV Camille.pdf",
    lettre="/home/neko/Candidatures/Pixelia_2026-12-01/Lettre Camille.pdf",
)

FORMULAIRE = [
    _champ(0, "first_name", "Prénom", obligatoire=True),
    _champ(1, "last_name", "Nom", obligatoire=True),
    _champ(2, "email", "Email", obligatoire=True),
    _champ(3, "phone", "Téléphone"),
    _champ(4, "resume", "CV", "fichier", obligatoire=True),
    _champ(5, "cover_letter", "Lettre de motivation", "fichier"),
    _champ(6, "question_101", "Profil LinkedIn"),
    _champ(7, "question_102", "Pourquoi souhaitez-vous rejoindre Pixelia ?", "long"),
    _champ(8, "question_103", "Quel est votre employeur actuel ?"),
    _champ(9, "question_104", "Avez-vous besoin d'un visa ?", "choix", obligatoire=True),
    _champ(10, "question_106", "Décrivez un projet dont vous êtes fier", "long"),
    _champ(11, "question_107", "Prétentions salariales (brut annuel)"),
    _champ(12, "question_108", "Nom d'usage pendant les entretiens"),
]


def test_greenhouse_joint_le_cv_puis_la_lettre_avant_tout_texte():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")

    assert [(f.index, f.chemin) for f in greenhouse.fichiers(FORMULAIRE, VALEURS)] == [
        (4, VALEURS.cv),
        (5, VALEURS.lettre),
    ]
    assert greenhouse.attente_apres_fichiers > 0


def test_greenhouse_place_les_champs_usuels_les_pretentions_et_les_reponses():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")

    consignes = greenhouse.consignes(FORMULAIRE, VALEURS)

    assert [(c.index, c.valeur, c.etat) for c in consignes] == [
        (0, "Camille", "rempli"),
        (1, "Martin", "rempli"),
        (2, "camille@persona.example", "rempli"),
        (3, "+33 1 00 00 00 00", "rempli"),
        (6, "https://www.linkedin.com/in/camille-persona", "rempli"),
        # Réponse longue : toujours à vérifier.
        (7, "Pour la qualité de vos produits de données.", "a_verifier"),
        # Même libellé que la Question, Réponse validée, champ d'une ligne.
        (8, "Lumen Analytics", "rempli"),
        # Réponse pas encore validée par l'utilisateur.
        (10, "Un détecteur d'anomalies sur des capteurs.", "a_verifier"),
        (11, "48000", "a_verifier"),
    ]


def test_un_libelle_proche_de_la_question_est_une_correspondance_incertaine():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")

    consignes = greenhouse.consignes([_champ(0, "question_9", "Votre employeur actuel ?")], VALEURS)

    assert [(c.valeur, c.etat) for c in consignes] == [("Lumen Analytics", "a_verifier")]


def test_un_libelle_sans_rapport_ne_recoit_aucune_reponse():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")

    assert (
        greenhouse.consignes([_champ(0, "question_9", "Votre couleur préférée ?")], VALEURS) == []
    )


def test_la_reponse_a_la_question_pre_chargee_passe_avant_les_mots_du_libelle():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")
    valeurs = VALEURS.model_copy(
        update={
            "reponses": [
                ReponseAPlacer(
                    question="Prétentions salariales et disponibilité ?",
                    cle_ats="greenhouse:question_7",
                    texte="45 à 50 k€, disponible en janvier.",
                    validee=True,
                )
            ]
        }
    )

    consignes = greenhouse.consignes(
        [_champ(0, "question_7", "Prétentions salariales et disponibilité ?")], valeurs
    )

    assert [c.valeur for c in consignes] == ["45 à 50 k€, disponible en janvier."]


@pytest.mark.parametrize(
    "libelle", ["How did you hear about us? (LinkedIn, Indeed…)", "Avez-vous un compte GitHub ?"]
)
def test_un_libelle_qui_cite_seulement_linkedin_ou_github_ne_recoit_pas_le_lien(libelle):
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")

    assert greenhouse.consignes([_champ(0, "question_9", libelle)], VALEURS) == []


@pytest.mark.parametrize("libelle", ["LinkedIn Profile", "URL de votre profil LinkedIn", "GitHub"])
def test_un_champ_du_profil_linkedin_ou_github_recoit_le_lien(libelle):
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")

    [consigne] = greenhouse.consignes([_champ(0, "question_9", libelle)], VALEURS)

    assert consigne.valeur in (VALEURS.linkedin, VALEURS.github)


def test_une_valeur_absente_du_dossier_ne_donne_pas_de_consigne():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")
    vide = ValeursDuDossier()

    assert greenhouse.consignes(FORMULAIRE, vide) == []
    assert greenhouse.fichiers(FORMULAIRE, vide) == []


def test_le_bilan_donne_un_etat_a_chaque_champ_rempli_saisi_ou_obligatoire():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")
    avant = [_champ(1, "last_name", "Nom", obligatoire=True, rempli=True)]
    consignes = [c for c in greenhouse.consignes(FORMULAIRE, VALEURS) if c.index in (0, 7)]
    fichiers = greenhouse.fichiers(FORMULAIRE, VALEURS)[:1]
    apres = [
        _champ(0, "first_name", "Prénom", obligatoire=True, rempli=True),
        _champ(1, "last_name", "Nom", obligatoire=True, rempli=True),
        _champ(2, "email", "Email", obligatoire=True),
        _champ(4, "resume", "CV", "fichier", obligatoire=True, rempli=True),
        _champ(7, "question_102", "Pourquoi ?", "long", rempli=True),
        _champ(9, "question_104", "Visa ?", "choix", obligatoire=True),
        _champ(12, "question_108", "Nom d'usage"),
    ]

    etats = bilan(apres, deja_saisis=avant, consignes=consignes, fichiers=fichiers)

    assert [(e.index, e.libelle, e.etat) for e in etats] == [
        (0, "Prénom", "rempli"),
        (1, "Nom", "deja_saisi"),
        (2, "Email", "obligatoire_non_rempli"),
        (4, "CV", "rempli"),
        (7, "Pourquoi ?", "a_verifier"),
        (9, "Visa ?", "obligatoire_non_rempli"),
    ]


def test_un_champ_vide_apres_sa_consigne_est_signale_s_il_est_obligatoire():
    greenhouse = reconnaitre_ats("https://job-boards.greenhouse.io/pixelia/jobs/4000001")
    consignes = [c for c in greenhouse.consignes(FORMULAIRE, VALEURS) if c.index == 0]

    etats = bilan(
        [_champ(0, "first_name", "Prénom", obligatoire=True)],
        deja_saisis=[],
        consignes=consignes,
        fichiers=[],
    )

    assert [e.etat for e in etats] == ["obligatoire_non_rempli"]
