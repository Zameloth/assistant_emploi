"""Choix proposés par règles pour les Questions à choix (#119) : le seam est `proposer_choix`, de
la question, ses options et les faits connus à l'option proposée, ou au message qui dit quoi
ajouter aux Attentes."""

import pytest

from assistant_emploi.depot.fichiers import Situation
from assistant_emploi.redaction.choix_proposes import Faits, proposer_choix

OUI_NON = ["Yes", "No"]


def _faits(situation: dict | None = None, **autres) -> Faits:
    valeurs = {"disponibilite": "Immédiate", "ville": "Paris", "source": "linkedin"} | autres
    return Faits(situation=Situation.model_validate(situation or {}), **valeurs)


SITUATION = {
    "autorisation_travail": {"france": True, "ue": True, "etats_unis": False},
    "besoin_visa": {"france": False, "ue": False, "etats_unis": True},
    "relocation": {"ouverte": True},
    "teletravail": "hybride",
}


@pytest.mark.parametrize(
    ("question", "options", "attendue"),
    [
        ("Are you legally authorized to work in the United States?", OUI_NON, "No"),
        ("Are you legally authorized to work in France?", OUI_NON, "Yes"),
        ("Êtes-vous autorisé(e) à travailler en Allemagne ?", ["Oui", "Non"], "Oui"),
        (
            "Will you now or in the future require visa sponsorship to work in the United States?",
            OUI_NON,
            "Yes",
        ),
        ("Avez-vous besoin d'un visa pour travailler en France ?", ["Oui", "Non"], "Non"),
        ("Do you require sponsorship for work authorization in the US?", OUI_NON, "Yes"),
        ("Are you authorized to work in the EU without sponsorship?", OUI_NON, "Yes"),
        ("Are you authorized to work in the U.S. without sponsorship?", OUI_NON, "No"),
        ("Are you open to relocation?", OUI_NON, "Yes"),
        ("Êtes-vous mobile géographiquement ?", ["Oui", "Non"], "Oui"),
        ("Do you have the right to work in France?", OUI_NON, "Yes"),
        ("Acceptez-vous le télétravail hybride ?", ["Oui", "Non"], "Oui"),
        ("What is your preferred work arrangement?", ["Remote", "Hybrid", "On-site"], "Hybrid"),
        ("Seriez-vous prêt à déménager ?", ["Oui", "Non"], "Oui"),
        (
            "Quel rythme de télétravail souhaitez-vous ?",
            ["100 % sur site", "Hybride", "Full remote"],
            "Hybride",
        ),
        ("Are you comfortable with a hybrid work schedule?", OUI_NON, "Yes"),
        (
            "When can you start?",
            ["Immediately", "Within 1 month", "In more than 3 months"],
            "Immediately",
        ),
    ],
)
def test_une_question_de_situation_recoit_l_option_des_attentes(question, options, attendue):
    proposition = proposer_choix(question, options, _faits(SITUATION))

    assert proposition.choix is not None, proposition.message
    assert proposition.choix.option == attendue
    assert proposition.choix.source == "attentes"
    assert proposition.choix.justification
    assert proposition.message is None


@pytest.mark.parametrize(
    ("question", "champ"),
    [
        (
            "Are you legally authorized to work in the United States?",
            "situation.autorisation_travail.etats_unis",
        ),
        ("Avez-vous besoin d'un visa pour travailler en France ?", "situation.besoin_visa.france"),
        ("Are you open to relocation?", "situation.relocation"),
        ("Are you comfortable with a hybrid work schedule?", "situation.teletravail"),
    ],
)
def test_sans_base_le_message_nomme_le_champ_des_attentes_a_completer(question, champ):
    proposition = proposer_choix(question, OUI_NON, _faits())

    assert proposition.choix is None
    assert champ in proposition.message
    assert proposition.message.startswith("À toi de voir")


@pytest.mark.parametrize(
    ("question", "options"),
    [
        ("I agree to the Privacy Policy", ["Yes", "No"]),
        ("Consentez-vous au traitement de vos données personnelles ?", ["Oui", "Non"]),
        ("I certify that I am authorized to work in France", ["Yes", "No"]),
        ("Candidate notice", ["I acknowledge"]),
        ("Gender", ["Male", "Female", "Decline To Self Identify"]),
        ("VeteranStatus", ["I am not a protected veteran", "I don't wish to answer"]),
        ("Disability status", OUI_NON),
        ("Pronouns", ["She/her", "He/him"]),
        ("How would you describe your racial/ethnic background?", ["White", "Asian"]),
        ("Êtes-vous en situation de handicap (RQTH) ?", ["Oui", "Non"]),
        ("Do you authorize us to contact you about hybrid roles?", OUI_NON),
        ("J'autorise le traitement de mes données, y compris la relocation", ["Oui", "Non"]),
        ("I confirm I understand this is a hybrid role", OUI_NON),
        ("Do you require reasonable accommodation such as hybrid work?", OUI_NON),
        ("Do you identify as Black, authorized to work in France?", OUI_NON),
        ("How did you hear about us?", ["LinkedIn", "I don't wish to answer"]),
    ],
)
def test_consentements_et_diversite_ne_recoivent_jamais_de_proposition(question, options):
    proposition = proposer_choix(question, options, _faits(SITUATION))

    assert proposition.choix is None
    assert "Attentes" not in proposition.message


def test_la_source_de_l_offre_repond_a_comment_avez_vous_connu_ce_poste():
    proposition = proposer_choix(
        "Comment avez-vous connu ce poste ?",
        ["Un ami", "LinkedIn", "Welcome to the Jungle"],
        _faits(source="wttj"),
    )

    assert proposition.choix.option == "Welcome to the Jungle"
    assert proposition.choix.source == "offre"


@pytest.mark.parametrize("source", ["manuel", "inconnue", None, "hellowork"])
def test_une_source_absente_des_options_ou_inconnue_ne_propose_rien(source):
    proposition = proposer_choix(
        "How did you hear about this job?", ["LinkedIn", "Other"], _faits(source=source)
    )

    assert proposition.choix is None


def test_habiter_deja_sur_place_est_un_fait_du_profil_quand_les_attentes_ne_disent_rien():
    question = "Do you live in Paris or are you open to relocation?"

    assert proposer_choix(question, OUI_NON, _faits()).choix.source == "profil"
    assert proposer_choix(question, OUI_NON, _faits(SITUATION)).choix.source == "attentes"
    ailleurs = proposer_choix(question, OUI_NON, _faits(ville="Nice"))
    assert ailleurs.choix is None and "situation.relocation" in ailleurs.message


def test_une_relocation_limitee_a_des_lieux_ne_vaut_que_pour_eux():
    faits = _faits({"relocation": {"ouverte": True, "lieux": ["Lyon"]}})

    a_lyon = proposer_choix("Are you willing to relocate to Lyon?", OUI_NON, faits)
    a_palo_alto = proposer_choix("Are you willing to relocate to Palo Alto, CA?", OUI_NON, faits)

    assert a_lyon.choix.option == "Yes"
    assert a_palo_alto.choix is None
    assert "situation.relocation.lieux" in a_palo_alto.message


def test_une_question_qui_ne_nomme_pas_le_pays_porte_un_doute():
    question = "Are you authorized to work in the country for which you applied?"

    en_france = proposer_choix(question, OUI_NON, _faits(SITUATION, ville_offre="Courbevoie"))
    a_londres = proposer_choix(question, OUI_NON, _faits(SITUATION, ville_offre="London, UK"))

    assert en_france.choix.option == "Yes" and "pays" in en_france.choix.doute
    assert a_londres.choix is None and "royaume_uni" in a_londres.message


@pytest.mark.parametrize(
    ("question", "options"),
    [
        ("Are you authorized to work in India?", OUI_NON),  # un pays hors des Attentes
        ("Do you need relocation assistance?", OUI_NON),
        ("Are you unable to relocate?", OUI_NON),
        ("Do you hold a valid work visa for France?", OUI_NON),
        ("How many years of Python experience do you have?", ["0 - 1 year", "1 - 3 years"]),
        ("Are you authorized to work in France?", ["Citizen", "Work permit"]),
        ("Are you authorized to work in France?", ["Yes, citizen", "Yes, permit", "No"]),
        ("Are you comfortable working fully remote?", OUI_NON),  # un souhait n'est pas un refus
        ("Are you available to travel?", OUI_NON),
        ("Do you have experience building visa payment systems?", OUI_NON),
        ("Are you authorized to work in France, or will you require sponsorship?", OUI_NON),
        ("Is your work authorization temporary?", OUI_NON),
        ("Does your work authorization expire?", OUI_NON),
        ("Are you authorized to work in the country of Brazil?", OUI_NON),
        ("Avez-vous une autorisation de travail pour l'Inde ?", ["Oui", "Non"]),
        ("Do you need to relocate for this role?", OUI_NON),
        ("Would you require relocation to Paris?", OUI_NON),
        ("Have you ever relocated for a job?", OUI_NON),
        ("Is hybrid work a dealbreaker for you?", OUI_NON),
        ("This role is hybrid. Do you live more than 50km from the office?", OUI_NON),
        ("Are you comfortable with a hybrid schedule and 50% travel?", OUI_NON),
        ("Are you eligible to work weekends?", OUI_NON),
        ("Which best describes your current work arrangement?", ["Remote", "Hybrid", "On-site"]),
    ],
)
def test_dans_le_doute_sur_la_question_ou_les_options_rien_n_est_propose(question, options):
    proposition = proposer_choix(question, options, _faits(SITUATION))

    assert proposition.choix is None
    assert proposition.message


def test_une_option_qui_ajoute_une_precision_porte_un_doute():
    proposition = proposer_choix(
        "Are you authorized to work in France?",
        ["Yes, but I need a work permit", "No"],
        _faits(SITUATION),
    )

    assert proposition.choix.doute


@pytest.mark.parametrize(
    ("question", "attendue"),
    [
        ("Are you legally authorized to work in France?", "Yes"),
        ("Êtes-vous autorisé à travailler en France ?", "Oui"),
        ("How did you hear about this job?", "LinkedIn"),
    ],
)
def test_sans_options_lues_la_proposition_est_un_texte_libre_qui_le_dit(question, attendue):
    proposition = proposer_choix(question, None, _faits(SITUATION))

    assert proposition.choix.option == attendue
    assert "options" in proposition.choix.doute


def test_le_lieu_de_l_offre_ne_remplace_pas_celui_que_nomme_la_question():
    faits = _faits({"relocation": {"ouverte": True, "lieux": ["Lyon"]}}, ville_offre="Lyon")

    assert proposer_choix("Are you willing to relocate to Berlin?", OUI_NON, faits).choix is None
    assert proposer_choix("Are you willing to relocate?", OUI_NON, faits).choix.option == "Yes"


def test_une_option_hybride_ne_dit_pas_le_full_remote():
    proposition = proposer_choix(
        "What is your preferred work arrangement?",
        ["On-site", "Hybrid (2 days remote)"],
        _faits({"teletravail": "full_remote"}),
    )

    assert proposition.choix is None


def test_sans_rythme_souhaite_les_options_suffisent_a_nommer_le_champ():
    proposition = proposer_choix(
        "What is your preferred work arrangement?", ["Remote", "Hybrid", "On-site"], _faits()
    )

    assert "situation.teletravail" in proposition.message


def test_l_irlande_du_nord_n_est_pas_dans_l_union_europeenne():
    proposition = proposer_choix(
        "Are you authorized to work in Northern Ireland?", OUI_NON, _faits(SITUATION)
    )

    assert "royaume_uni" in proposition.message
