"""Des champs lus dans le DOM aux Questions de formulaire (#65) : heuristiques, puis l'étage
`triage` pour les champs d'une ligne qu'elles ne savent pas classer."""

import asyncio

import pytest
from balises_support import entre_balises
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.collecte.ats.port import Options, QuestionAts
from assistant_emploi.llm import JournalCouts, SocleLLM
from assistant_emploi.navigateur.port import ChampLu, PageLue
from assistant_emploi.redaction.questions_page import (
    QuestionsLues,
    TrieurLLM,
    TriIndisponible,
    questions_de_la_page,
)

URL = "https://candidature.example.com/postuler"


def _champ(libelle: str, balise: str = "textarea", **autres) -> ChampLu:
    return ChampLu(balise=balise, libelle=libelle, document=URL, **autres)


class TrieurSimule:
    """Garde les champs dont le libellé est dans `questions` ; ou lève `erreur`."""

    def __init__(self, questions: set[str] = frozenset(), erreur: Exception | None = None):
        self._questions = questions
        self._erreur = erreur
        self.recus: list[list[str]] = []

    async def trier(self, champs):
        self.recus.append([c.libelle for c in champs])
        if self._erreur:
            raise self._erreur
        return [rang for rang, c in enumerate(champs) if c.libelle in self._questions]


def _lire(*champs: ChampLu, trieur: TrieurSimule | None = None) -> QuestionsLues:
    page = PageLue(url=URL, titre="Postuler", champs=list(champs))
    return asyncio.run(questions_de_la_page(page, trieur or TrieurSimule()))


def test_une_zone_de_texte_est_une_question_avec_sa_limite_et_son_obligation():
    lues = _lire(
        _champ("Pourquoi souhaitez-vous nous rejoindre ?✱", limite=1000),
        _champ("Décrivez un projet dont vous êtes fier *", balise="editable"),
        _champ("Un mot sur votre parcours", obligatoire=True),
    )

    assert lues.questions == [
        QuestionAts("Pourquoi souhaitez-vous nous rejoindre ?", obligatoire=True, limite=1000),
        QuestionAts("Décrivez un projet dont vous êtes fier", obligatoire=True),
        QuestionAts("Un mot sur votre parcours", obligatoire=True),
    ]
    assert lues.champs_non_tries == 0


def test_les_champs_usuels_sont_ecartes_sans_appeler_le_tri():
    trieur = TrieurSimule()
    lues = _lire(
        _champ("Prénom", balise="input", autocomplete="given-name"),
        _champ("Votre profil", balise="input", nom="linkedin_url"),
        _champ("Adresse postale"),
        _champ("Lettre de motivation"),
        _champ("Votre CV", balise="input"),
        _champ("Prétentions salariales", balise="input"),
        _champ("Ville", balise="input"),
        _champ("", balise="input"),
        trieur=trieur,
    )

    assert lues == QuestionsLues()
    assert trieur.recus == []


def test_la_limite_annoncee_par_l_aide_ou_le_texte_indicatif_vaut_maxlength_absent():
    lues = _lire(
        _champ("Qu'est-ce qui vous attire ?", aide="Maximum 500 caractères."),
        _champ("Parlez-nous d'un échec", indication="1 200 caractères maximum"),
        _champ("Votre motivation (2000 characters max)"),
        _champ("Un projet", limite=300, aide="Au plus 400 caractères"),
        _champ("Votre parcours en 200 mots"),
    )

    assert [q.limite for q in lues.questions] == [500, 1200, 2000, 300, None]


def test_les_champs_d_une_ligne_non_usuels_passent_au_tri_qui_garde_les_questions():
    trieur = TrieurSimule({"Parlez-nous d'un échec"})
    lues = _lire(
        _champ("Pourquoi nous ?"),
        _champ("Quel est votre employeur actuel ?", balise="input"),
        _champ("Parlez-nous d'un échec", balise="input", indication="En quelques phrases"),
        _champ("Prénom", balise="input"),
        trieur=trieur,
    )

    assert trieur.recus == [["Quel est votre employeur actuel ?", "Parlez-nous d'un échec"]]
    assert [q.question for q in lues.questions] == ["Pourquoi nous ?", "Parlez-nous d'un échec"]
    assert lues.champs_non_tries == 0


def test_une_zone_de_texte_d_une_iframe_passe_au_tri_meme_avec_son_label():
    trieur = TrieurSimule({"En quoi ce poste vous correspond-il ?"})
    widget = "https://avis.example.net/bandeau"
    lues = _lire(
        _champ("Pourquoi nous ?"),
        ChampLu(
            balise="textarea", libelle="En quoi ce poste vous correspond-il ?", document=widget
        ),
        ChampLu(balise="textarea", libelle="Un commentaire sur notre site ?", document=widget),
        trieur=trieur,
    )

    assert trieur.recus == [
        ["En quoi ce poste vous correspond-il ?", "Un commentaire sur notre site ?"]
    ]
    assert [q.question for q in lues.questions] == [
        "Pourquoi nous ?",
        "En quoi ce poste vous correspond-il ?",
    ]


def test_sans_tri_les_questions_certaines_restent_et_les_incertains_sont_comptes():
    lues = _lire(
        _champ("Pourquoi nous ?"),
        _champ("Quel est votre employeur actuel ?", balise="input"),
        _champ("Parlez-nous d'un échec", balise="input"),
        trieur=TrieurSimule(erreur=TriIndisponible("modèle injoignable")),
    )

    assert [q.question for q in lues.questions] == ["Pourquoi nous ?"]
    assert lues.champs_non_tries == 2


def test_une_question_posee_deux_fois_n_est_gardee_qu_une_fois():
    lues = _lire(
        _champ("Pourquoi nous ?"),
        _champ("pourquoi  NOUS ? *", obligatoire=False),
    )

    assert lues.questions == [QuestionAts("Pourquoi nous ?")]


INCERTAINS = [
    _champ("Quel est votre employeur actuel ?", balise="input"),
    _champ("Entreprise actuelle", balise="input"),
    _champ("Parlez-nous d'un échec et de ce que vous en avez appris", balise="input"),
    _champ("Comment avez-vous connu Pixelia ?", balise="input"),
    _champ("En une phrase, pourquoi ce poste ?", balise="input"),
    _champ("Années d'expérience en Python", balise="input"),
    _champ("Développeur Python Nous cherchons un développeur passionné.", libelle_explicite=False),
    _champ("Informations complémentaires", libelle_explicite=False),
    _champ("Votre plus grand échec ?", libelle_explicite=False),
    _champ("Un commentaire sur notre site carrière ?"),
    _champ("Qu'avez-vous pensé de notre processus de recrutement ?"),
]


def test_l_etage_triage_garde_les_champs_qui_demandent_un_texte_redige(socle_sur_cassettes):
    rangs = asyncio.run(TrieurLLM(socle_sur_cassettes).trier(INCERTAINS))

    assert sorted(rangs) == [2, 4, 8]


class _SourcePanne:
    def modele(self, etage, prompt):
        def panne(messages, info):
            raise ModelHTTPError(503, "modele-simule")

        return FunctionModel(panne, model_name="modele-simule")


def test_les_champs_lus_sont_entre_leurs_balises(engine):
    """Le contenu tiers est balisé (#121) : les libellés viennent de la page."""
    recus = []

    class Source:
        def modele(self, etage, prompt):
            def repondre(messages, info):
                recus.extend(
                    str(p.content)
                    for m in messages
                    for p in m.parts
                    if isinstance(p, UserPromptPart)
                )
                sortie = {"questions": []}
                return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

            return FunctionModel(repondre, model_name="modele-simule")

    asyncio.run(TrieurLLM(SocleLLM(Source(), JournalCouts(engine))).trier(INCERTAINS[:1]))

    [message] = recus
    [champs] = entre_balises(message, "champs")
    assert champs == "[1] (champ d'une ligne) Libellé : Quel est votre employeur actuel ?"


def test_un_modele_injoignable_rend_le_tri_indisponible(engine):
    trieur = TrieurLLM(SocleLLM(_SourcePanne(), JournalCouts(engine)))

    with pytest.raises(TriIndisponible):
        asyncio.run(trieur.trier(INCERTAINS))


def test_une_zone_de_texte_au_libelle_seulement_devine_passe_au_tri():
    trieur = TrieurSimule({"Votre plus grand échec ?"})
    lues = _lire(
        _champ("Développeur Python Nous cherchons un développeur.", libelle_explicite=False),
        _champ("Votre plus grand échec ?", libelle_explicite=False),
        trieur=trieur,
    )

    assert trieur.recus == [
        ["Développeur Python Nous cherchons un développeur.", "Votre plus grand échec ?"]
    ]
    assert [q.question for q in lues.questions] == ["Votre plus grand échec ?"]


def test_les_champs_a_choix_sont_des_questions_a_choix_sans_passer_par_le_tri():
    trieur = TrieurSimule()

    lues = _lire(
        _champ("Êtes-vous prêt à déménager ? *", balise="choix", options=["Oui", "Non"]),
        _champ("Vos langages", balise="choix", options=["Python", "SQL"], multiple=True),
        _champ("Besoin d'un visa ?", balise="choix", libelle_explicite=False),
        trieur=trieur,
    )

    assert lues.questions == [] and trieur.recus == []
    assert lues.a_choix == [
        QuestionAts(
            "Êtes-vous prêt à déménager ?", obligatoire=True, choix=Options(("Oui", "Non"))
        ),
        QuestionAts("Vos langages", choix=Options(("Python", "SQL"), multiple=True)),
        QuestionAts("Besoin d'un visa ?", choix=Options(None)),
    ]


def test_les_choix_des_champs_usuels_et_des_pretentions_sont_ecartes():
    lues = _lire(
        _champ("Pays", balise="choix", options=["France", "Belgique"]),
        _champ("Prétentions salariales", balise="choix", options=["< 40 k€", "> 40 k€"]),
        _champ("Are your salary expectations in line with our hybrid role?", balise="choix"),
        _champ("Region", balise="choix", autocomplete="address-level1", options=["A", "B"]),
        _champ(
            "Are you authorized to work in the country for which you applied?",
            balise="choix",
            options=["Yes", "No"],
        ),
    )

    assert [q.question for q in lues.a_choix] == [
        "Are you authorized to work in the country for which you applied?"
    ]
