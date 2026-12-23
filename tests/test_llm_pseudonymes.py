"""Pseudonymisation de ce qui part chez le fournisseur LLM (#120) : les valeurs personnelles du
persona deviennent des jetons, et reviennent dans ce que le modèle rend."""

import pytest

from assistant_emploi.llm.pseudonymes import DonneesPersonnelles, Pseudonymes, en_clair

PERSONA = DonneesPersonnelles(
    prenom="Camille",
    nom="Martin",
    email="camille.martin@example.com",
    telephone="06 12 34 56 78",
    linkedin="camille-martin-exemple",
    github="camille-martin-exemple-gh",
)


@pytest.fixture
def pseudonymes() -> Pseudonymes:
    return Pseudonymes(PERSONA)


def test_le_nom_le_prenom_et_les_coordonnees_deviennent_des_jetons(pseudonymes):
    texte = (
        "Camille Martin (camille.martin@example.com, 06 12 34 56 78) : "
        "https://www.linkedin.com/in/camille-martin-exemple, github.com/camille-martin-exemple-gh. "
        "Camille n'a jamais fait de Spark. CAMILLE MARTIN."
    )

    masque = pseudonymes.masquer(texte)

    for valeur in ("Camille", "CAMILLE", "Martin", "MARTIN", "example.com", "34 56", "exemple"):
        assert valeur not in masque
    assert masque.startswith("[[PRENOM]] [[NOM]] ([[EMAIL]], [[TELEPHONE]])")
    assert "linkedin.com/in/[[LINKEDIN]]" in masque
    assert pseudonymes.demasquer(masque).startswith(
        "Camille Martin (camille.martin@example.com, 06 12 34 56 78)"
    )


def test_le_telephone_est_reconnu_quelle_que_soit_son_ecriture(pseudonymes):
    masque = pseudonymes.masquer("Tél. 06.12.34.56.78, 0612345678 ou +33 6 12 34 56 78.")

    assert masque == "Tél. [[TELEPHONE]], [[TELEPHONE]] ou [[TELEPHONE]]."


def test_un_mot_qui_contient_le_nom_n_est_pas_touche(pseudonymes):
    assert pseudonymes.masquer("La Martinique et la camilleraie") == (
        "La Martinique et la camilleraie"
    )


def test_ce_qui_sert_au_jugement_reste_en_clair(pseudonymes):
    texte = "Master à l'ENSAE, stage chez Lumen Analytics de 2024 à 2025, Paris."

    assert pseudonymes.masquer(texte) == texte


def test_les_champs_sensibles_du_profil_deviennent_des_jetons():
    profil = (
        "\\cvitem{Date de naissance}{12/03/1999}\n"
        "Nationalité : française\n"
        "Situation familiale : célibataire\n"
        "Âge : 27 ans\n"
        "Date of birth: March 12, 1999 -- Nationality: French\n"
    )
    pseudonymes = Pseudonymes(DonneesPersonnelles.depuis(PERSONA, profils=[profil]))

    masque = pseudonymes.masquer(profil + "Née le 12/03/1999, de nationalité française.")

    for valeur in ("1999", "française", "French", "célibataire", "27 ans"):
        assert valeur not in masque
    assert "[[NAISSANCE]]" in masque and "[[NATIONALITE]]" in masque
    assert "[[SITUATION]]" in masque and "[[AGE]]" in masque
    for texte in ("Nationalité : française", "Nationality: French"):
        assert pseudonymes.demasquer(pseudonymes.masquer(texte)) == texte


def test_un_profil_sans_champ_sensible_n_en_ajoute_aucun():
    donnees = DonneesPersonnelles.depuis(
        PERSONA, profils=["3 ans d'expérience en Python, de 2022 à 2025"]
    )

    assert donnees.sensibles == []


def test_un_telephone_sans_chiffres_n_est_pas_masque():
    pseudonymes = Pseudonymes(PERSONA.model_copy(update={"telephone": "Sur demande"}))

    assert pseudonymes.masquer("Téléphone : Sur demande") == "Téléphone : Sur demande"


def test_un_jeton_inconnu_ou_abime_reste_et_est_signale(pseudonymes):
    texte = pseudonymes.demasquer("Bonjour [[PRENOM]], signé [[RECRUTEUR]] et [[ NOM ]].")

    assert texte.startswith("Bonjour Camille,")
    assert pseudonymes.jetons_restants(texte) == ["[[RECRUTEUR]]", "[[ NOM ]]"]
    assert pseudonymes.jetons_restants("Rien à signaler [1] [[x]]") == []


def test_les_ecritures_latex_des_valeurs_sont_masquees_aussi():
    """Le Profil, le `CLAUDE.md` et les lettres partent en LaTeX : accents en commandes,
    espaces insécables `~`."""
    pseudonymes = Pseudonymes(
        DonneesPersonnelles(prenom="Théo", nom="François", telephone="06 12 34 56 78")
    )

    masque = pseudonymes.masquer(
        "Th\\'eo Fran\\c{c}ois, Th\\'{e}o~Fran\\c cois, {\\'E}cole, 06~12~34~56~78."
    )

    assert masque == ("[[PRENOM]] [[NOM]], [[PRENOM]]~[[NOM]], {\\'E}cole, [[TELEPHONE]].")


def test_un_champ_sensible_ecrit_en_latex_est_lu_en_entier_et_masque_en_mot_entier():
    profil = "Nationalit\\'e : Fran\\c{c}aise\\\\ Mobilité : toute la France"
    pseudonymes = Pseudonymes(DonneesPersonnelles.depuis(PERSONA, profils=[profil]))

    masque = pseudonymes.masquer(profil + " Nationalité française.")

    assert "aise" not in masque
    assert "toute la France" in masque
    assert masque.count("[[NATIONALITE]]") == 2


def test_le_texte_d_une_offre_part_tel_quel_meme_s_il_ressemble_au_profil():
    """Une valeur du Profil qui tombe dans une Offre est une information de l'Offre (#120)."""
    pseudonymes = Pseudonymes(DonneesPersonnelles.depuis(PERSONA, profils=["Âge : 27 ans"]))
    offre = "Startup fondée il y a 27 ans. Contact : Julie Martin."

    masque = pseudonymes.masquer(f"Profil de Camille, 27 ans.\n{en_clair(offre)}\nCamille")

    assert masque == f"Profil de [[PRENOM]], [[AGE]].\n{offre}\n[[PRENOM]]"


def test_une_marque_glissee_dans_l_offre_ne_decouvre_rien():
    pseudonymes = Pseudonymes(PERSONA)
    offre = "Fin\ue001 puis \ue000début"

    masque = pseudonymes.masquer(f"{en_clair(offre)} Camille")

    assert masque == "Fin puis début [[PRENOM]]"


def test_sans_donnees_les_marques_sont_retirees():
    assert Pseudonymes(DonneesPersonnelles()).masquer(f"a {en_clair('Camille')} b") == "a Camille b"
