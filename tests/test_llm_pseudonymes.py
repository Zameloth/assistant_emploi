"""Pseudonymisation de ce qui part chez le fournisseur LLM (#120) : les valeurs personnelles du
persona deviennent des jetons, et reviennent dans ce que le modèle rend."""

import pytest

from assistant_emploi.llm.pseudonymes import (
    DonneesPersonnelles,
    Pseudonymes,
    en_clair,
    page_capturee,
    recruteurs_de,
)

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


def test_dans_une_offre_seules_les_informations_du_recruteur_deviennent_des_jetons():
    """Une Offre n'est pas un Profil : on n'y cherche pas les valeurs du candidat (« 27 ans »
    y est une information de l'Offre), mais le recruteur n'y part pas (#120)."""
    pseudonymes = Pseudonymes(DonneesPersonnelles.depuis(PERSONA, profils=["Âge : 27 ans"]))
    offre = (
        "Startup fondée il y a 27 ans, à Paris. Contact : Julie Morel, "
        "julie.morel@acme.example.fr ou 06 39 98 12 34. Postulez avant le 12/01/2027."
    )

    requete = pseudonymes.pour_une_requete()
    masque = requete.masquer(f"Profil de Camille, 27 ans.\n{en_clair(offre)}")

    assert masque == (
        "Profil de [[PRENOM]], [[AGE]].\n"
        "Startup fondée il y a 27 ans, à Paris. Contact : [[RECRUTEUR]], "
        "[[CONTACT]] ou [[NUMERO]]. Postulez avant le 12/01/2027."
    )
    assert requete.demasquer("À l'attention de [[RECRUTEUR]]") == ("À l'attention de Julie Morel")


def test_le_nom_tire_de_l_adresse_du_recruteur_est_masque_dans_l_offre():
    requete = Pseudonymes(PERSONA).pour_une_requete()

    masque = requete.masquer(
        en_clair("Écrivez à paul.durand@acme.example.fr. Paul Durand vous répondra.")
    )

    assert masque == "Écrivez à [[CONTACT]]. [[RECRUTEUR]] vous répondra."
    assert requete.demasquer("[[RECRUTEUR]]") == "Paul Durand"


def test_deux_recruteurs_ont_deux_jetons():
    requete = Pseudonymes(PERSONA).pour_une_requete()

    masque = requete.masquer(en_clair("Recruteur : Julie Morel. Hiring manager: Paul Durand."))

    assert masque == "Recruteur : [[RECRUTEUR]]. Hiring manager: [[RECRUTEUR2]]."
    assert requete.demasquer("[[RECRUTEUR2]]") == "Paul Durand"


def test_une_marque_glissee_dans_l_offre_ne_decouvre_rien():
    pseudonymes = Pseudonymes(PERSONA)
    offre = "Fin\ue001 puis \ue000début"

    masque = pseudonymes.pour_une_requete().masquer(f"{en_clair(offre)} Camille")

    assert masque == "Fin puis début [[PRENOM]]"


def test_sans_donnees_les_marques_sont_retirees():
    requete = Pseudonymes(DonneesPersonnelles()).pour_une_requete()

    assert requete.masquer(f"a {en_clair('Camille')} b") == "a Camille b"


def test_un_recruteur_nomme_avant_son_offre_dans_la_requete_est_masque():
    requete = Pseudonymes(PERSONA).pour_une_requete()
    lettre, offre = "À l'attention de Julie Morel", en_clair("Contact : Julie Morel")

    requete.apprendre(offre)

    assert requete.masquer(lettre) == "À l'attention de [[RECRUTEUR]]"


def test_les_jetons_des_recruteurs_suivent_l_ordre_d_apparition():
    offre = en_clair("Écrire à paul.durand@acme.example.fr ou anne.leroy@acme.example.fr.")

    masque = Pseudonymes(PERSONA).pour_une_requete().masquer(offre)

    assert masque == "Écrire à [[CONTACT]] ou [[CONTACT2]]."
    requete = Pseudonymes(PERSONA).pour_une_requete()
    requete.masquer(offre)
    assert requete.demasquer("[[RECRUTEUR]] puis [[RECRUTEUR2]]") == "Paul Durand puis Anne Leroy"


def test_une_recruteuse_qui_porte_le_prenom_du_candidat_garde_son_jeton_entier():
    requete = Pseudonymes(PERSONA).pour_une_requete()

    masque = requete.masquer(
        f"{en_clair('Contact : Camille Durand')} Madame Camille Durand, Camille"
    )

    assert masque == "Contact : [[RECRUTEUR]] Madame [[RECRUTEUR]], [[PRENOM]]"


def test_une_page_capturee_masque_le_candidat_et_le_recruteur():
    page = page_capturee("Bonjour Camille Martin\nOffre : Data Scientist\nContact : Julie Morel")

    masque = Pseudonymes(PERSONA).pour_une_requete().masquer(page)

    assert masque == "Bonjour [[PRENOM]] [[NOM]]\nOffre : Data Scientist\nContact : [[RECRUTEUR]]"


def test_une_offre_qui_ne_part_pas_est_retiree_du_message():
    requete = Pseudonymes(PERSONA).pour_une_requete()

    masque = requete.masquer(recruteurs_de("Contact : Julie Morel") + "Merci Julie Morel")

    assert masque == "Merci [[RECRUTEUR]]"
