"""Le classement LLM des emails reçus, rejoué sur cassettes (étage `triage`) : le jeu synthétique
couvre chaque classe, le rattachement par les règles ou par l'étage `triage`, et l'absence de
rattachement. `ENREGISTRER_CASSETTES=1` (avec `OPENROUTER_API_KEY`) enregistre les manquantes."""

import asyncio
from datetime import datetime

from detection_support import INSTANT, boite_de, classement_simule, depot_transitions  # noqa: F401
from sqlalchemy.orm import Session

from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.detection import detecter_transitions, lister_sans_suite
from assistant_emploi.messagerie.releve import relever
from assistant_emploi.suivi.suggestions import lister_suggestions

FICHIERS = (
    "INBOX/refus_contact.eml",
    "INBOX/entretien_domaine.eml",
    "INBOX/accuse_nom_dans_objet.eml",
    "INBOX/profil_transmis_contact.eml",
    "INBOX/reponse_contact.eml",
    "INBOX/reouverture_tardive.eml",
    "INBOX/cabinet_refus.eml",
    "INBOX/lettre_information.eml",
    "Sent/relance_brumeval.eml",
    "Sent/relance_dunelec.eml",
    "Sent/envoi_atelier.eml",
    "Sent/message_personnel.eml",
)


def test_le_jeu_synthetique_donne_la_suggestion_attendue_pour_chaque_classe(
    engine,
    depot,
    socle_sur_cassettes,
):
    horloge = HorlogeReglable(INSTANT)
    relever(boite_de(*FICHIERS), engine, horloge)

    asyncio.run(detecter_transitions(depot, engine, socle_sur_cassettes, horloge))

    with Session(engine) as session:
        obtenu = {s.message.objet: s for s in lister_suggestions(session)}
        non_rattaches = [m.objet for m in lister_sans_suite(session)]
    assert {objet: (s.dossier, s.type) for objet, s in obtenu.items()} == {
        "Suite à votre candidature - Data Analyst": ("Brumeval_2026-11-02", "refus"),
        "Proposition d'entretien technique": ("Cobaltix_2026-11-03", "entretien"),
        "Accusé de réception : Brumeval - Data Analyst": (
            "Brumeval_2026-11-02",
            "accuse_reception",
        ),
        "Votre profil": ("Brumeval_2026-11-02", "profil_transmis"),
        "Quelques précisions sur votre candidature": ("Brumeval_2026-11-02", "reponse"),
        "Votre candidature chez Dunelec": ("Dunelec_2026-09-01", "reouverture"),
        "Votre candidature au poste d'Ingénieur BI": ("Cobaltix_2026-11-03", "refus"),
        # La relance à Brumeval (« Relance - candidature Data Analyst ») vient après ses réponses :
        # c'est un échange, sans suggestion.
        "Relance - candidature Data Engineer": ("Dunelec_2026-09-01", "relance_detectee"),
        "Candidature Ingénieur Machine Learning junior": (
            "Atelier-Quantique_2026-11-05",
            "envoi_detecte",
        ),
    }
    assert non_rattaches == ["Les offres de la semaine"]
    entretien = obtenu["Proposition d'entretien technique"]
    assert (entretien.date_entretien, entretien.type_entretien) == (
        datetime(2026, 12, 15, 14, 30, tzinfo=PARIS),
        "technique",
    )
    reouverture = obtenu["Votre candidature chez Dunelec"]
    assert (reouverture.date_entretien, reouverture.type_entretien) == (
        datetime(2026, 12, 14, 11, 0, tzinfo=PARIS),
        "rh",
    )


def test_la_ligne_d_une_candidature_sans_entreprise_connue_n_a_pas_de_separateur_vide():
    from assistant_emploi.messagerie.classement import CandidatureVisee, _ligne

    sans = CandidatureVisee("Entreprise-inconnue_2026-12-03", "", "Data Scientist")
    avec = CandidatureVisee("Lumen_2026-12-03", "Lumen", "Data Scientist")

    assert _ligne(sans) == "Entreprise-inconnue_2026-12-03 | Data Scientist"
    assert _ligne(avec) == "Lumen_2026-12-03 | Lumen | Data Scientist"
