"""« Lire cette page » (#65) : des champs lus dans le DOM du navigateur supervisé aux Questions
de formulaire de la Candidature.

Des heuristiques d'abord. Les Champs usuels (identité, coordonnées, liens, disponibilité), les
Prétentions, le CV et la lettre sont écartés : la vue du formulaire les donne déjà. Une zone de
texte (ou un éditeur de texte riche) nommée par son `<label>` ou ses attributs ARIA est une
Question : une Réponse rédigée. Les autres champs restants sont incertains : un champ texte
d'une ligne (« employeur actuel » est un champ factuel, « Parlez-nous d'un échec » une
Question), ou une zone de texte dont le libellé est seulement deviné d'après le texte qui la
précède (ce peut être un titre de section ou la description de l'Offre), ou une zone de texte
d'une iframe (un widget d'avis ou de contact du site carrière y pose aussi ses questions). Les
incertains passent à l'étage `triage` du Socle LLM, en un seul appel ; s'il est indisponible,
ils sont comptés comme non triés, et les Questions certaines sont gardées.

Un choix (liste, boutons, cases) est une Question à choix (#119), gardée à part : elle n'appelle
pas de Réponse rédigée, ni de tri. Seuls les choix des Champs usuels et des Prétentions sont
écartés.

La limite de caractères est le `maxlength` du champ, sinon celle que son libellé, son aide ou
son texte indicatif annoncent (« Maximum 500 caractères »).
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.settings import ModelSettings

from assistant_emploi.collecte.ats.port import CHAMPS_USUELS, Options, QuestionAts
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.balises import baliser
from assistant_emploi.navigateur.port import ChampLu, PageLue
from assistant_emploi.redaction.choix_proposes import sujet_de
from assistant_emploi.texte import sans_accents_minuscules

logger = logging.getLogger(__name__)

PROMPT = Path(__file__).parent / "prompts" / "tri_champs_formulaire.v2.md"

_USUELS_DE_LA_PAGE = re.compile(
    r"\b(?:lettre de motivation|cover letter|motivation letter|cv|resume|curriculum|"
    r"ville|city|code postal|postal code|zip|pays|country|nationalite|nationality|"
    r"date de naissance|birth|civilite|genre|gender|url|lien)\b"
)
"""Les champs usuels propres à un formulaire en ligne, au-delà de ceux des ATS
(`CHAMPS_USUELS`) ; comparés sans accents ni majuscules."""

_PRETENTIONS = re.compile(r"\b(?:salary|salaire|pretentions|remuneration)\b")

_ATTRIBUTS_USUELS = re.compile(
    r"(?:^|[^a-z])(?:first|last|full|given|family)?_?name(?:$|[^a-z])|email|e_mail|phone|"
    r"mobile|address|city|zip|postal|country|linkedin|github|website|portfolio|resume|"
    r"salary|org(?:anization)?$|company"
)
"""Les noms et identifiants de champ (`name`, `id`) des champs usuels."""

_AUTOCOMPLETE_SANS_SENS = frozenset({"", "on", "off"})
"""Toute autre valeur d'`autocomplete` (given-name, email, address-line1…) dit un champ usuel."""

_MARQUES_OBLIGATOIRE = re.compile(
    r"\s*(?:[*✱]|\((?:obligatoire|requis|required)\))\s*$", re.IGNORECASE
)
_MARQUES_FACULTATIF = re.compile(r"\s*\((?:facultatif|optionnel|optional)\)\s*$", re.IGNORECASE)

_LIMITE_ANNONCEE = re.compile(
    r"(\d{1,3}(?:[   .,]\d{3})+|\d+)\s*(?:caract[eè]res|characters|chars|signes)",
    re.IGNORECASE,
)


class TriIndisponible(Exception):
    """Le tri des champs incertains n'a pas abouti (modèle injoignable, sortie inutilisable)."""


class Trieur(Protocol):
    """Port : parmi des champs incertains, ceux qui posent une Question de formulaire."""

    async def trier(self, champs: Sequence[ChampLu]) -> list[int]:
        """Les rangs (depuis 0) des champs qui sont des Questions. Lève `TriIndisponible`."""
        ...


@dataclass(frozen=True)
class QuestionsLues:
    """Les Questions de formulaire tirées d'une page lue."""

    questions: list[QuestionAts] = field(default_factory=list)
    """Celles à réponse rédigée, dans l'ordre de la page, sans doublon."""
    a_choix: list[QuestionAts] = field(default_factory=list)
    """Les Questions à choix, de même."""
    champs_non_tries: int = 0
    """Les champs incertains que le tri n'a pas pu classer : ils ne sont pas dans `questions`."""


def _libelle_et_obligation(champ: ChampLu) -> tuple[str, bool]:
    texte = " ".join((champ.libelle or champ.indication or "").split())
    obligatoire = champ.obligatoire
    while True:
        if _MARQUES_OBLIGATOIRE.search(texte):
            texte, obligatoire = _MARQUES_OBLIGATOIRE.sub("", texte), True
        elif _MARQUES_FACULTATIF.search(texte):
            texte = _MARQUES_FACULTATIF.sub("", texte)
        else:
            return texte, obligatoire


def _libelle_usuel(libelle: str) -> bool:
    return bool(
        CHAMPS_USUELS.search(libelle) or _USUELS_DE_LA_PAGE.search(sans_accents_minuscules(libelle))
    )


def est_une_question_a_choix(question: QuestionAts) -> bool:
    """Le choix est-il une Question à choix, et non un Champ usuel ou les Prétentions ?"""
    return question.choix is not None and (
        _sujet_connu(question) or not _libelle_usuel(question.question)
    )


def _sujet_connu(question: QuestionAts) -> bool:
    """Une question dont une règle connaît le sujet est une Question à choix, même si elle nomme un
    champ usuel (« … authorized to work in the country… ») ; les Prétentions jamais."""
    assert question.choix is not None
    return (
        _PRETENTIONS.search(sans_accents_minuscules(question.question)) is None
        and sujet_de(question.question, question.choix.libelles) is not None
    )


def _usuel(champ: ChampLu, libelle: str) -> bool:
    if (champ.autocomplete or "").strip().lower() not in _AUTOCOMPLETE_SANS_SENS:
        return True
    if _libelle_usuel(libelle):
        return True
    attributs = (sans_accents_minuscules(a) for a in (champ.nom, champ.identifiant) if a)
    return any(_ATTRIBUTS_USUELS.search(a) for a in attributs)


def _limite(champ: ChampLu) -> int | None:
    if champ.limite:
        return champ.limite
    for texte in (champ.aide, champ.indication, champ.libelle):
        trouvee = _LIMITE_ANNONCEE.search(texte or "")
        if trouvee:
            return int(re.sub(r"\D", "", trouvee.group(1)))
    return None


async def questions_de_la_page(page: PageLue, trieur: Trieur) -> QuestionsLues:
    """Les Questions de formulaire de la page lue, dans son ordre."""
    a_choix = _questions_a_choix(page)
    candidates: list[tuple[QuestionAts, ChampLu | None]] = []
    vus: set[str] = set()
    for champ in page.champs:
        if champ.balise == "choix":
            continue
        libelle, obligatoire = _libelle_et_obligation(champ)
        cle = sans_accents_minuscules(libelle)
        if not libelle or cle in vus or _usuel(champ, libelle):
            continue
        vus.add(cle)
        question = QuestionAts(libelle, obligatoire=obligatoire, limite=_limite(champ))
        certaine = (
            champ.balise != "input" and champ.libelle_explicite and champ.document == page.url
        )
        candidates.append((question, None if certaine else champ))

    incertains = [champ for _, champ in candidates if champ is not None]
    gardes: set[int] = set()
    non_tries = 0
    if incertains:
        try:
            rangs = await trieur.trier(incertains)
            gardes = {id(incertains[r]) for r in rangs if 0 <= r < len(incertains)}
        except TriIndisponible as erreur:
            logger.warning("tri de %d champs incertains impossible : %s", len(incertains), erreur)
            non_tries = len(incertains)
    return QuestionsLues(
        questions=[q for q, champ in candidates if champ is None or id(champ) in gardes],
        a_choix=a_choix,
        champs_non_tries=non_tries,
    )


def _questions_a_choix(page: PageLue) -> list[QuestionAts]:
    questions: dict[str, QuestionAts] = {}
    for champ in page.champs:
        if champ.balise != "choix":
            continue
        libelle, obligatoire = _libelle_et_obligation(champ)
        options = tuple(champ.options) if champ.options is not None else None
        question = QuestionAts(
            libelle, obligatoire=obligatoire, choix=Options(options, multiple=champ.multiple)
        )
        if libelle and (_sujet_connu(question) or not _usuel(champ, libelle)):
            questions.setdefault(sans_accents_minuscules(libelle), question)
    return list(questions.values())


REGLAGES_TRI = ModelSettings(temperature=0)


class _SortieDuTri(BaseModel):
    questions: list[int] = Field(
        description="Les numéros des champs qui posent une Question de formulaire."
    )


_SORTES = {"input": "champ d'une ligne", "textarea": "zone de texte", "editable": "zone de texte"}


def _message(champs: Sequence[ChampLu]) -> str:
    blocs = []
    for numero, champ in enumerate(champs, start=1):
        provenance = "" if champ.libelle_explicite else ", libellé deviné"
        lignes = [
            f"[{numero}] ({_SORTES[champ.balise]}{provenance}) "
            f"Libellé : {champ.libelle or '(aucun)'}"
        ]
        if champ.indication:
            lignes.append(f"    Texte indicatif : {champ.indication}")
        if champ.aide:
            lignes.append(f"    Aide : {champ.aide}")
        blocs.append("\n".join(lignes))
    return baliser("champs", "\n".join(blocs))


class TrieurLLM:
    """Adaptateur du port `Trieur` sur le Socle LLM (étage `triage`)."""

    def __init__(self, socle: SocleLLM, prompt: Prompt | None = None) -> None:
        self._socle = socle
        self._prompt = prompt or Prompt.charger(PROMPT)

    async def trier(self, champs: Sequence[ChampLu]) -> list[int]:
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=_SortieDuTri,
            model_settings=REGLAGES_TRI,
            retries=1,
        )
        try:
            sortie = (await agent.run(_message(champs))).output
        except (UnexpectedModelBehavior, ModelAPIError) as erreur:
            raise TriIndisponible(str(erreur)) from erreur
        return [numero - 1 for numero in sortie.questions]
