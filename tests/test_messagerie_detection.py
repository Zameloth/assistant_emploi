"""La détection des transitions par email : les messages relevés deviennent des Suggestions
(jamais une transition directe) ou, à défaut de Candidature, restent visibles non rattachés.

La boîte est factice (`.eml` synthétiques de `fixtures/transitions`), le Dépôt emploi un dépôt git
temporaire de suivis fabriqués, l'horloge réglable. Le classement LLM est simulé ici, par objet
de message : `test_messagerie_classement.py` le rejoue sur cassettes.
"""

import asyncio
import datetime as dt
from datetime import datetime

import pytest
from detection_support import (  # noqa: F401
    EMAILS,
    INSTANT,
    ClassementSimule,
    boite_de,
    classement_simule,
    depot_transitions,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.depot.port import Transition
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import SocleLLM
from assistant_emploi.llm.couts import JournalCouts
from assistant_emploi.messagerie.detection import (
    ESSAIS_MAX,
    detecter_transitions,
    lister_sans_suite,
)
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.messagerie.releve import relever
from assistant_emploi.suivi.suggestions import (
    SuggestionCaduque,
    confirmer_suggestion,
    lister_suggestions,
    marquer_caduques,
)


def _detecter(engine, depot, boite, classement):
    horloge = HorlogeReglable(INSTANT)
    relever(boite, engine, horloge)
    socle = SocleLLM(classement, JournalCouts(engine))
    asyncio.run(detecter_transitions(depot, engine, socle, horloge))


def _suggestions(engine):
    with Session(engine) as session:
        return lister_suggestions(session)


def _message(engine, objet_commence_par: str) -> MessageReleve:
    with Session(engine) as session:
        return session.scalars(
            select(MessageReleve).where(MessageReleve.objet.startswith(objet_commence_par))
        ).one()


def test_un_refus_d_un_contact_du_suivi_devient_une_suggestion_sans_toucher_le_depot(
    engine, depot, classement
):
    avant = depot.suivi("Brumeval_2026-11-02")

    _detecter(engine, depot, boite_de("INBOX/refus_contact.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == ("Brumeval_2026-11-02", "refus")
    assert suggestion.message.objet == "Suite à votre candidature - Data Analyst"
    assert suggestion.message.expediteur == "robin@brumeval.example.org"
    assert depot.suivi("Brumeval_2026-11-02") == avant
    message = _message(engine, "Suite à votre candidature")
    assert (message.dossier_rattache, message.rattache_par, message.classe) == (
        "Brumeval_2026-11-02",
        "regle",
        "refus",
    )
    assert message.traite_le is not None


def test_un_message_deja_traite_n_est_jamais_relu(engine, depot, classement):
    boite = boite_de("INBOX/refus_contact.eml")
    _detecter(engine, depot, boite, classement)

    _detecter(engine, depot, boite, classement)

    assert len(_suggestions(engine)) == 1
    assert classement.appels == 1


def test_un_entretien_propose_depuis_le_domaine_de_l_entreprise_porte_sa_date_et_son_type(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("INBOX/entretien_domaine.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == ("Cobaltix_2026-11-03", "entretien")
    assert suggestion.date_entretien == datetime(2026, 12, 15, 14, 30, tzinfo=PARIS)
    assert suggestion.type_entretien == "technique"
    assert _message(engine, "Proposition d'entretien").rattache_par == "regle"


def test_un_accuse_de_reception_d_une_plateforme_se_rattache_par_le_nom_de_l_entreprise(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("INBOX/accuse_nom_dans_objet.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == ("Brumeval_2026-11-02", "accuse_reception")
    assert _message(engine, "Accusé").rattache_par == "regle"


@pytest.mark.parametrize(
    ("fichier", "dossier", "type_"),
    [
        ("INBOX/profil_transmis_contact.eml", "Brumeval_2026-11-02", "profil_transmis"),
        ("INBOX/reponse_contact.eml", "Brumeval_2026-11-02", "reponse"),
        # Un Entretien proposé après le silence propose la réouverture, pas un simple Entretien.
        ("INBOX/reouverture_tardive.eml", "Dunelec_2026-09-01", "reouverture"),
    ],
)
def test_chaque_classe_de_message_recu_devient_sa_suggestion(
    engine, depot, classement, fichier, dossier, type_
):
    _detecter(engine, depot, boite_de(fichier), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == (dossier, type_)


def test_sans_regle_qui_suffise_l_etage_triage_choisit_la_candidature(engine, depot, classement):
    _detecter(engine, depot, boite_de("INBOX/cabinet_refus.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == ("Cobaltix_2026-11-03", "refus")
    assert _message(engine, "Votre candidature au poste").rattache_par == "llm"


def test_un_message_que_rien_ne_rattache_reste_visible_comme_tel_sans_suggestion(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("INBOX/lettre_information.eml"), classement)

    assert _suggestions(engine) == []
    message = _message(engine, "Les offres de la semaine")
    assert message.traite_le is not None
    assert message.dossier_rattache is None
    with Session(engine) as session:
        assert [m.objet for m in lister_sans_suite(session)] == ["Les offres de la semaine"]


def test_un_email_envoye_a_un_recruteur_apres_l_envoi_devient_une_relance_detectee(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("Sent/relance_brumeval.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == ("Brumeval_2026-11-02", "relance_detectee")
    assert suggestion.message.objet == "Relance - candidature Data Analyst"
    assert classement.appels == 0  # les Envoyés ne passent jamais par le LLM


def test_un_email_envoye_pour_une_candidature_prete_devient_un_envoi_detecte(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("Sent/envoi_atelier.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == (
        "Atelier-Quantique_2026-11-05",
        "envoi_detecte",
    )


def test_un_email_envoye_a_un_proche_ne_donne_aucune_suggestion(engine, depot, classement):
    _detecter(engine, depot, boite_de("Sent/message_personnel.eml"), classement)

    assert _suggestions(engine) == []
    assert _message(engine, "Dimanche").traite_le is not None


def _confirmer(engine, depot, suggestion, **saisie):
    with Session(engine) as session, session.begin():
        confirmer_suggestion(session, depot, suggestion.id, HorlogeReglable(INSTANT), **saisie)


def _evenements(depot, dossier, type_):
    return [e for e in depot.suivi(dossier).evenements if e.type == type_]


def test_confirmer_un_refus_passe_la_candidature_a_refusee(engine, depot, classement):
    _detecter(engine, depot, boite_de("INBOX/refus_contact.eml"), classement)
    [suggestion] = _suggestions(engine)

    _confirmer(engine, depot, suggestion)

    assert depot.suivi("Brumeval_2026-11-02").etat == "refusee"


@pytest.mark.parametrize(
    ("fichier", "type_", "jour"),
    [
        ("INBOX/accuse_nom_dans_objet.eml", "accuse_reception", dt.date(2026, 12, 7)),
        ("INBOX/profil_transmis_contact.eml", "profil_transmis", dt.date(2026, 12, 8)),
        ("INBOX/reponse_contact.eml", "reponse", dt.date(2026, 12, 9)),
        ("Sent/relance_brumeval.eml", "relance", dt.date(2026, 12, 9)),
    ],
)
def test_confirmer_une_suggestion_d_evenement_l_ajoute_au_journal_a_la_date_de_l_email(
    engine, depot, classement, fichier, type_, jour
):
    _detecter(engine, depot, boite_de(fichier), classement)
    [suggestion] = _suggestions(engine)

    _confirmer(engine, depot, suggestion)

    [evenement] = _evenements(depot, suggestion.dossier, type_)
    assert evenement.date == jour
    assert depot.suivi(suggestion.dossier).etat == "envoyee"


def test_confirmer_la_reouverture_rouvre_la_candidature_par_l_entretien_propose(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("INBOX/reouverture_tardive.eml"), classement)
    [suggestion] = _suggestions(engine)

    _confirmer(engine, depot, suggestion)

    suivi = depot.suivi("Dunelec_2026-09-01")
    assert suivi.etat == "en_entretien"
    [entretien] = _evenements(depot, "Dunelec_2026-09-01", "entretien")
    assert (entretien.date, entretien.type_entretien) == (
        datetime(2026, 12, 14, 11, 0, tzinfo=PARIS),
        "rh",
    )


def test_confirmer_un_envoi_detecte_passe_la_candidature_a_envoyee_par_email(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("Sent/envoi_atelier.eml"), classement)
    [suggestion] = _suggestions(engine)

    _confirmer(engine, depot, suggestion)

    suivi = depot.suivi("Atelier-Quantique_2026-11-05")
    assert suivi.etat == "envoyee"
    assert (suivi.envoi.date, suivi.envoi.source) == (dt.date(2026, 12, 4), "LinkedIn")
    assert [e.date for e in suivi.evenements if e.type == "envoi"] == [dt.date(2026, 12, 4)]


def test_le_service_depot_enregistre_l_envoi_par_email_aussi_par_son_client_http(
    engine, depot, client_depot_http
):
    client_depot_http(depot).enregistrer_envoi_par_email(
        "Atelier-Quantique_2026-11-05", dt.date(2026, 12, 4)
    )

    suivi = depot.suivi("Atelier-Quantique_2026-11-05")
    assert (suivi.etat, suivi.envoi.date) == ("envoyee", dt.date(2026, 12, 4))


def test_une_suggestion_d_email_devient_caduque_si_la_candidature_a_change_d_etat(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("INBOX/refus_contact.eml"), classement)
    [suggestion] = _suggestions(engine)
    depot.appliquer_transition(
        "Brumeval_2026-11-02", Transition(vers="declinee", date=dt.date(2026, 12, 9))
    )

    with pytest.raises(SuggestionCaduque):
        _confirmer(engine, depot, suggestion)
    with Session(engine) as session, session.begin():
        assert marquer_caduques(session, depot, HorlogeReglable(INSTANT)) == 1


def test_confirmer_un_refus_date_la_transition_du_jour_de_l_email(engine, depot, classement):
    _detecter(engine, depot, boite_de("INBOX/refus_contact.eml"), classement)
    [suggestion] = _suggestions(engine)

    _confirmer(engine, depot, suggestion)

    [changement] = [
        e
        for e in depot.suivi("Brumeval_2026-11-02").evenements
        if e.type == "changement_etat" and e.vers == "refusee"
    ]
    assert changement.date == dt.date(2026, 12, 8)  # l'horloge, elle, est au 10


def test_un_nom_d_entreprise_seulement_dans_le_corps_ne_rattache_pas_par_regle(
    engine, depot, classement
):
    _detecter(engine, depot, boite_de("INBOX/nom_dans_le_corps.eml"), classement)

    message = _message(engine, "Votre dossier")
    assert (message.dossier_rattache, message.rattache_par) == (None, None)
    assert classement.appels == 1  # l'étage triage a été consulté, et n'a rien rattaché
    assert _suggestions(engine) == []


def test_un_email_a_un_proche_qui_cite_l_entreprise_n_est_pas_rattache(engine, depot, classement):
    _detecter(engine, depot, boite_de("Sent/proche_cite_entreprise.eml"), classement)

    assert _suggestions(engine) == []
    assert _message(engine, "Mon entretien chez Brumeval").dossier_rattache is None


def test_une_relance_envoyee_apres_une_reponse_recue_est_un_echange_sans_suggestion(
    engine, depot, classement
):
    # La réponse du recruteur (15 h) précède l'email envoyé (18 h 30) : c'est un échange.
    _detecter(
        engine,
        depot,
        boite_de("INBOX/reponse_contact.eml", "Sent/relance_brumeval.eml"),
        classement,
    )

    assert [s.type for s in _suggestions(engine)] == ["reponse"]
    assert _message(engine, "Relance - candidature").dossier_rattache == "Brumeval_2026-11-02"


def test_une_relance_envoyee_avant_une_reponse_recue_reste_une_relance(engine, depot, classement):
    boite = boite_de("Sent/relance_brumeval.eml")  # 9 déc., 18 h 30
    boite.deposer(
        "INBOX",
        (EMAILS / "INBOX/reponse_contact.eml")
        .read_bytes()
        .replace(b"Wed, 09 Dec 2026 15:00:00", b"Thu, 10 Dec 2026 08:00:00"),
    )

    _detecter(engine, depot, boite, classement)

    assert sorted(s.type for s in _suggestions(engine)) == ["relance_detectee", "reponse"]


def test_une_relance_a_une_candidature_sans_reponse_est_detectee(engine, depot, classement):
    _detecter(engine, depot, boite_de("Sent/relance_dunelec.eml"), classement)

    [suggestion] = _suggestions(engine)
    assert (suggestion.dossier, suggestion.type) == ("Dunelec_2026-09-01", "relance_detectee")


def test_deux_accuses_de_reception_ne_font_qu_une_suggestion(engine, depot, classement):
    _detecter(
        engine,
        depot,
        boite_de("INBOX/accuse_nom_dans_objet.eml", "INBOX/accuse_nom_dans_objet_2.eml"),
        classement,
    )

    assert [s.type for s in _suggestions(engine)] == ["accuse_reception"]


def test_un_message_d_une_candidature_close_reste_visible_sans_suite(engine, depot, classement):
    _detecter(engine, depot, boite_de("INBOX/ardoise_message.eml"), classement)

    assert _suggestions(engine) == []
    with Session(engine) as session:
        [message] = lister_sans_suite(session)
    assert message.objet == "Bonne nouvelle pour Ardoise"
    assert message.dossier == "Ardoise_2026-10-01"
    assert message.entreprise == "Ardoise"


def test_une_suggestion_traitee_n_est_plus_un_email_sans_suite(engine, depot, classement):
    _detecter(engine, depot, boite_de("INBOX/refus_contact.eml"), classement)

    with Session(engine) as session:
        assert lister_sans_suite(session) == []


def test_au_premier_passage_seuls_les_messages_de_moins_de_sept_jours_sont_lus(
    engine, depot, classement
):
    # `ancien_refus` date du 20 novembre, trois semaines avant l'horloge.
    _detecter(
        engine,
        depot,
        boite_de("INBOX/ancien_refus.eml", "INBOX/entretien_domaine.eml"),
        classement,
    )

    assert [s.type for s in _suggestions(engine)] == ["entretien"]
    assert classement.appels == 1
    ancien = _message(engine, "Suite à votre candidature - ancien")
    assert ancien.traite_le is not None
    with Session(engine) as session:
        assert lister_sans_suite(session) == []  # jamais montré : il date d'avant la détection


def test_un_classement_en_echec_n_empeche_pas_les_autres_messages(engine, depot):
    classement = ClassementSimule(en_panne=("Votre profil",))

    _detecter(
        engine,
        depot,
        boite_de("INBOX/profil_transmis_contact.eml", "INBOX/refus_contact.eml"),
        classement,
    )

    assert [s.type for s in _suggestions(engine)] == ["refus"]
    en_echec = _message(engine, "Votre profil")
    assert (en_echec.traite_le, en_echec.echecs_detection) == (None, 1)


def test_apres_trois_echecs_le_message_est_laisse_sans_suite_et_visible(engine, depot):
    classement = ClassementSimule(en_panne=("Votre profil",))
    boite = boite_de("INBOX/profil_transmis_contact.eml")

    for _ in range(ESSAIS_MAX):
        _detecter(engine, depot, boite, classement)
    appels = classement.appels
    _detecter(engine, depot, boite, classement)

    assert classement.appels == appels  # plus jamais retenté
    assert _suggestions(engine) == []
    with Session(engine) as session:
        [message] = lister_sans_suite(session)
    assert message.objet == "Votre profil"
