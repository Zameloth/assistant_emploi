"""Questions de formulaire pré-chargées depuis Greenhouse et Lever (#62) : le seam est
`questions(slug, id_offre)` des adaptateurs, sur des réponses enregistrées et anonymisées.

Greenhouse les publie dans son API (`?questions=true`). L'API publique des postings de Lever
ne les donne pas : le formulaire public de l'Offre (`jobs.lever.co/<site>/<id>/apply`) porte
le modèle JSON de chacune de ses cartes de questions, et c'est lui qui est lu.
"""

import json
from pathlib import Path

from assistant_emploi.collecte.ats import ClientEnregistre, Greenhouse, Lever, Reponse
from assistant_emploi.collecte.ats.port import Options, QuestionAts

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
_GH = "https://boards-api.greenhouse.io/v1/boards/exemple-logiciel/jobs/1000000001?questions=true"
_ID_LEVER = "11111111-2222-4333-8444-555555555555"
_LEVER = f"https://jobs.lever.co/exemple-analytique/{_ID_LEVER}/apply"


def _texte(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


def test_greenhouse_donne_les_questions_libres_au_dela_des_champs_usuels():
    corps = json.loads(_texte("greenhouse_questions.json"))
    client = ClientEnregistre({_GH: Reponse(200, corps)})

    questions = Greenhouse(client).questions("exemple-logiciel", "1000000001")

    assert [q for q in questions if q.choix is None] == [
        QuestionAts(
            cle="greenhouse:question_1000003",
            question="Why do you want to join Exemple Logiciel?",
            obligatoire=True,
        ),
        QuestionAts(
            cle="greenhouse:question_1000005",
            question="Additional Information",
            obligatoire=False,
        ),
    ]  # les `input_text` (ville, prénom d'usage…) sont des champs factuels courts : exclus


def test_greenhouse_donne_les_questions_a_choix_avec_leurs_options():
    url = _GH.replace("1000000001", "1000000002")
    client = ClientEnregistre(
        {url: Reponse(200, json.loads(_texte("greenhouse_questions_a_choix.json")))}
    )

    questions = Greenhouse(client).questions("exemple-logiciel", "1000000002")

    assert len(questions) == 7  # ni les champs usuels, ni le questionnaire de diversité (à part)
    assert questions[1] == QuestionAts(
        cle="greenhouse:question_2000002",
        question="How many years of professional software engineering experience do you have?",
        obligatoire=True,
        choix=Options(("0 - 1 year", "1 - 3 years", "3 - 5 years", "5 + years")),
    )
    assert questions[5].choix == Options(("LinkedIn", "Company website", "Other"), multiple=True)


def test_greenhouse_sans_l_offre_ne_donne_aucune_question():
    client = ClientEnregistre({_GH: Reponse(404, {"status": 404})})

    assert Greenhouse(client).questions("exemple-logiciel", "1000000001") is None


def test_lever_lit_les_questions_libres_du_formulaire_public_de_l_offre():
    client = ClientEnregistre({_LEVER: Reponse(200, None, texte=_texte("lever_apply.html"))})

    questions = Lever(client).questions("exemple-analytique", _ID_LEVER)

    assert [(q.question, q.obligatoire) for q in questions] == [
        ("What has been your favorite project or proudest accomplishment? Why?", False),
        ("Why do you want to work at Exemple Analytique?", False),
    ]
    assert len({q.cle for q in questions}) == 2
    assert all(q.cle.startswith("lever:") for q in questions)


def test_lever_essaie_l_instance_europeenne_quand_l_offre_n_est_pas_sur_l_americaine():
    client = ClientEnregistre(
        {
            _LEVER: Reponse(404, None),
            _LEVER.replace("jobs.lever.co", "jobs.eu.lever.co"): Reponse(
                200, None, texte=_texte("lever_apply.html")
            ),
        }
    )

    assert len(Lever(client).questions("exemple-analytique", _ID_LEVER)) == 2


def test_lever_lit_les_cartes_dans_n_importe_quel_ordre_d_attributs_et_ignore_une_carte_illisible(
    caplog,
):
    carte = (
        '{"id": "c1", "fields": [{"type": "textarea", "id": "f1", "text": "Why us?"}]}'
    ).replace('"', "&quot;")
    page = (
        '<form><input name="cards[c0][baseTemplate]" type="hidden" value="{pas du json">'
        f'<input name="cards[c1][baseTemplate]" type="hidden" value="{carte}"></form>'
    )
    client = ClientEnregistre({_LEVER: Reponse(200, None, texte=page)})

    questions = Lever(client).questions("exemple-analytique", _ID_LEVER)

    assert questions == [QuestionAts(cle="lever:c1:f1", question="Why us?")]
    assert "c0" in caplog.text
