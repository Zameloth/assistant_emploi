"""Questions de formulaire pré-chargées depuis Greenhouse et Lever (#62) : le seam est
`questions(slug, id_offre)` des adaptateurs, sur des réponses enregistrées et anonymisées.

Greenhouse les publie dans son API (`?questions=true`). L'API publique des postings de Lever
ne les donne pas : le formulaire public de l'Offre (`jobs.lever.co/<site>/<id>/apply`) porte
le modèle JSON de chacune de ses cartes de questions, et c'est lui qui est lu.
"""

import json
from pathlib import Path

from assistant_emploi.collecte.ats import ClientEnregistre, Greenhouse, Lever, Reponse
from assistant_emploi.collecte.ats.port import QuestionAts

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
_GH = "https://boards-api.greenhouse.io/v1/boards/exemple-logiciel/jobs/8771512002?questions=true"
_ID_LEVER = "6ed76ce8-4156-4b60-b120-403538bd66cd"
_LEVER = f"https://jobs.lever.co/exemple-analytique/{_ID_LEVER}/apply"


def _texte(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


def test_greenhouse_donne_les_questions_libres_au_dela_des_champs_usuels():
    corps = json.loads(_texte("greenhouse_questions.json"))
    client = ClientEnregistre({_GH: Reponse(200, corps)})

    questions = Greenhouse(client).questions("exemple-logiciel", "8771512002")

    assert questions == [
        QuestionAts(
            cle="greenhouse:question_38115711002",
            question="It is important to us to create an accessible and inclusive interview "
            "experience. Please let us know if there are any adjustments we can make to assist "
            "you during the hiring and interview process.",
            obligatoire=False,
        ),
        QuestionAts(
            cle="greenhouse:question_38115712002",
            question="What is your Exemple Logiciel username?",
            obligatoire=False,
        ),
    ]


def test_greenhouse_sans_l_offre_ne_donne_aucune_question():
    client = ClientEnregistre({_GH: Reponse(404, {"status": 404})})

    assert Greenhouse(client).questions("exemple-logiciel", "8771512002") is None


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
