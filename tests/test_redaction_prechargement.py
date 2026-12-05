"""Pré-chargement des Questions de formulaire dès « en préparation » (#62) : le seam est
`precharger_depuis_l_ats`, sur les réponses enregistrées de Greenhouse et Lever."""

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse, registre_ats
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.redaction.formulaire import lister_questions, precharger_depuis_l_ats

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
MOMENT = datetime(2026, 12, 5, 9, tzinfo=UTC)
URL_GH = (
    "https://boards-api.greenhouse.io/v1/boards/exemple-logiciel/jobs/8771512002?questions=true"
)
ID_LEVER = "6ed76ce8-4156-4b60-b120-403538bd66cd"
URL_LEVER = f"https://jobs.lever.co/exemple-analytique/{ID_LEVER}/apply"
CLIENT = ClientEnregistre(
    {
        URL_GH: Reponse(200, json.loads((FIXTURES / "greenhouse_questions.json").read_text())),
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
        engine, "https://boards.greenhouse.io/exemple-logiciel/jobs/8771512002", "Exemple_1"
    )

    nouvelles = precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)
    encore = precharger_depuis_l_ats(engine, registre_ats(CLIENT), dossier, moment=MOMENT)

    questions = _questions(engine, dossier)
    assert [q.id for q in questions] == nouvelles and encore == []
    assert [(q.origine, q.statut) for q in questions] == [("greenhouse", "a_generer")] * 2
    assert questions[1].question == "What is your Exemple Logiciel username?"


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
