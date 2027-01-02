"""Pré-chargement des Questions de formulaire dès « en préparation » (#62) : le seam est
`precharger_depuis_l_ats`, sur les réponses enregistrées de Greenhouse et Lever."""

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse, registre_ats
from assistant_emploi.collecte.ats.port import Options, QuestionAts
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.fichiers import Situation
from assistant_emploi.navigateur.port import PageLue
from assistant_emploi.redaction.choix_proposes import Faits
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.redaction.formulaire import (
    ajouter_questions,
    completer_les_options,
    enregistrer_lecture_page,
    lister_questions,
    lister_questions_a_choix,
    precharger_depuis_l_ats,
)
from assistant_emploi.redaction.questions_page import QuestionsLues

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
MOMENT = datetime(2026, 12, 5, 9, tzinfo=UTC)
URL_GH = (
    "https://boards-api.greenhouse.io/v1/boards/exemple-logiciel/jobs/1000000001?questions=true"
)
URL_GH_CHOIX = URL_GH.replace("1000000001", "1000000002")
ID_LEVER = "11111111-2222-4333-8444-555555555555"
URL_LEVER = f"https://jobs.lever.co/exemple-analytique/{ID_LEVER}/apply"
CLIENT = ClientEnregistre(
    {
        URL_GH: Reponse(200, json.loads((FIXTURES / "greenhouse_questions.json").read_text())),
        URL_GH_CHOIX: Reponse(
            200, json.loads((FIXTURES / "greenhouse_questions_a_choix.json").read_text())
        ),
        URL_LEVER: Reponse(200, None, texte=(FIXTURES / "lever_apply.html").read_text()),
    }
)


def _candidature(engine, url: str, dossier: str) -> str:
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session,
            source="LinkedIn",
            entreprise="Exemple",
            titre="Ingénieur",
            url=url,
            vue_le=MOMENT,
        ).offre
        inscrire_je_postule(session, dossier, offre_id=offre.id, moment=MOMENT)
    return dossier


def _questions(engine, dossier: str):
    with Session(engine) as session:
        return lister_questions(session, dossier)


def test_les_questions_greenhouse_sont_prechargees_une_seule_fois(engine):
    dossier = _candidature(
        engine, "https://boards.greenhouse.io/exemple-logiciel/jobs/1000000001", "Exemple_1"
    )

    nouvelles = precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)
    encore = precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)

    questions = _questions(engine, dossier)
    assert [q.id for q in questions] == nouvelles and encore == []
    assert [(q.origine, q.statut) for q in questions] == [("greenhouse", "a_generer")] * 2
    assert questions[0].question == "Why do you want to join Exemple Logiciel?"


def test_les_questions_lever_sont_prechargees_depuis_le_formulaire_public(engine):
    dossier = _candidature(
        engine, f"https://jobs.lever.co/exemple-analytique/{ID_LEVER}", "Exemple_2"
    )

    precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)

    assert [(q.origine, q.question) for q in _questions(engine, dossier)] == [
        ("lever", "What has been your favorite project or proudest accomplishment? Why?"),
        ("lever", "Why do you want to work at Exemple Analytique?"),
    ]


def test_une_offre_hors_greenhouse_et_lever_n_a_rien_a_precharger(engine):
    dossier = _candidature(engine, "https://example.com/exemple/1", "Exemple_3")
    client = ClientEnregistre({})

    assert precharger_depuis_l_ats(engine, registre_ats(client), dossier, moment=MOMENT) == []
    assert client.appels == []


def test_une_question_deja_collee_par_theo_n_est_pas_prechargee_de_nouveau(engine):
    dossier = _candidature(
        engine, f"https://jobs.lever.co/exemple-analytique/{ID_LEVER}", "Exemple_4"
    )
    with Session(engine) as session, session.begin():
        ajouter_questions(
            session,
            dossier,
            "saisie",
            [QuestionAts(question="why do you want to work at  Exemple Analytique?")],
            moment=MOMENT,
        )

    nouvelles = precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)

    assert len(nouvelles) == 1
    assert [q.origine for q in _questions(engine, dossier)] == ["saisie", "lever"]


FAITS = Faits(Situation(), disponibilite="Immédiate", source="linkedin")
GH_CHOIX = "https://boards.greenhouse.io/exemple-logiciel/jobs/1000000002"


def _a_choix(engine, dossier: str):
    with Session(engine) as session:
        return lister_questions_a_choix(session, dossier, FAITS)


def test_les_questions_a_choix_greenhouse_sont_prechargees_avec_leurs_options(engine):
    dossier = _candidature(engine, GH_CHOIX, "Exemple_5")

    for _ in range(2):
        a_rediger = precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)

    assert a_rediger == [] and _questions(engine, dossier) == []  # aucune Réponse à rédiger
    questions = _a_choix(engine, dossier)
    assert len(questions) == 6  # les Prétentions sont écartées, comme les Champs usuels
    assert not any("salary" in q.question for q in questions)
    assert questions[1].options == ["0 - 1 year", "1 - 3 years", "3 - 5 years", "5 + years"]
    connu_par = questions[-1]
    assert (connu_par.multiple, connu_par.obligatoire, connu_par.origine) == (
        True,
        True,
        "greenhouse",
    )
    assert connu_par.proposition.choix.option == "LinkedIn"


def _page_lue(url: str, *questions: QuestionAts) -> tuple[PageLue, QuestionsLues]:
    return PageLue(url=url, titre="", champs=[]), QuestionsLues(a_choix=list(questions))


MENU_FERME = QuestionAts(
    question="Are you legally authorized to work in the  United States?", choix=Options(None)
)


def test_un_menu_ferme_de_la_page_prend_ses_options_a_l_api_de_l_ats_de_la_page(engine):
    # L'Offre vient d'une alerte : seule l'URL de la page révèle l'ATS.
    dossier = _candidature(engine, "https://www.linkedin.com/jobs/view/4000000001", "Exemple_6")
    page, lues = _page_lue(GH_CHOIX, MENU_FERME)

    completees = completer_les_options(engine, registre_ats(CLIENT), dossier, page, lues)

    assert [q.choix for q in completees.a_choix] == [Options(("Yes", "No"))]


def test_sans_menu_ferme_ou_sans_ats_rien_n_est_demande_a_l_api(engine):
    dossier = _candidature(engine, "https://example.com/exemple/7", "Exemple_7")
    client = ClientEnregistre({})
    lisible = QuestionAts(question="Visa ?", choix=Options(("Oui", "Non")))

    for page, lues in (
        _page_lue(GH_CHOIX, lisible),
        _page_lue("https://example.com/postuler", MENU_FERME),
    ):
        assert completer_les_options(engine, registre_ats(client), dossier, page, lues) == lues
    assert client.appels == []


def test_une_api_en_panne_laisse_le_menu_ferme_sans_ses_options(engine):
    dossier = _candidature(engine, GH_CHOIX, "Exemple_8")
    page, lues = _page_lue(GH_CHOIX, MENU_FERME)
    client = ClientEnregistre({URL_GH_CHOIX: Reponse(500, None)})

    assert completer_les_options(engine, registre_ats(client), dossier, page, lues) == lues


def test_une_question_relue_avec_ses_options_les_gagne_sans_doublon(engine):
    dossier = _candidature(engine, "https://example.com/exemple/9", "Exemple_9")
    lisible = QuestionAts(question=MENU_FERME.question, choix=Options(("Yes", "No")))

    for question in (MENU_FERME, lisible, MENU_FERME):
        page, lues = _page_lue("https://example.com/postuler", question)
        with Session(engine) as session, session.begin():
            enregistrer_lecture_page(session, dossier, page, lues, moment=MOMENT)

    assert [q.options for q in _a_choix(engine, dossier)] == [["Yes", "No"]]
