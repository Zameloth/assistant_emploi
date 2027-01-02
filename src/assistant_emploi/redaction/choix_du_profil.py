"""Choix proposés tirés du Profil (#131), dans le worker, pour les Questions à choix qu'aucune
règle de `choix_proposes` ne couvre (« combien d'années d'expérience en Python ? »).

Usage :

    proposeur = ProposeurDeChoix(engine=..., socle=..., depot=..., horloge=...)
    for question_id in choix_a_proposer(session, dossier):
        await proposeur.proposer(question_id)

Un agent (étage `triage`) choisit parmi les options lues, d'après le Profil et les Fiches projet.
Le code tient les garde-fous : une option que le formulaire n'a pas, ou une citation qui n'est ni
dans le Profil ni dans une Fiche projet, est refusée à l'agent ; après `RELANCES` refus, il n'y a
pas de Choix proposé. Quand l'agent hésite, il rend les options de la plus basse à la plus
haute ; le code remet lui-même des durées dans l'ordre. La première est proposée, et le Choix
proposé porte un doute.

Contrairement au choix d'une règle, celui-ci est gardé en base : il n'est demandé qu'une fois.
"""

import asyncio
import logging
import re
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.settings import ModelSettings
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import FicheProjet
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.balises import baliser
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache
from assistant_emploi.redaction.choix_proposes import ChoixPropose
from assistant_emploi.redaction.generation import ERREURS_TRANSITOIRES, fiches_en_texte
from assistant_emploi.redaction.latex import texte_brut
from assistant_emploi.redaction.modeles import OffreVisee, offre_balisee
from assistant_emploi.redaction.models import DossierEnBase, QuestionAChoixEnBase
from assistant_emploi.redaction.termes import termes_pas_d_experience
from assistant_emploi.texte import normaliser_pour_comparaison, retirer_commentaires_latex

logger = logging.getLogger(__name__)

PROMPT = Path(__file__).parent / "prompts" / "choix_du_profil.v1.md"

REGLAGES = ModelSettings(temperature=0)

RELANCES = 2
"""Les nouvelles sorties demandées à l'agent après une option ou une citation refusée."""

SOURCE_PROFIL = "profil"


class ChoixAReprendre(RuntimeError):
    """Le fournisseur ou le service Dépôt a fait défaut : le worker reprend le travail."""


class CitationDuParcours(BaseModel):
    source: str = Field(description="`profil`, ou l'identifiant de la Fiche projet citée.")
    extrait: str = Field(description="Un passage recopié mot pour mot de cette source.")


class SortieChoix(BaseModel):
    options: list[str] = Field(
        description="L'option retenue, recopiée telle quelle ; en cas d'hésitation, les options "
        "possibles, de la plus basse à la plus haute. Vide sans base pour choisir."
    )
    justification: str = Field(description="Ce qui a été compté, en une ou deux phrases.")
    citations: list[CitationDuParcours] = Field(
        default_factory=list, description="Les passages qui soutiennent le choix."
    )


class _Question(BaseModel):
    """Ce que le travail lit de la base, avant tout appel."""

    dossier: str
    question: str
    options: list[str]
    multiple: bool
    offre_id: int | None
    offre: OffreVisee


def choix_a_proposer(session: Session, dossier: str) -> list[int]:
    """Les Questions à choix de la Candidature qui attendent le modèle."""
    return list(
        session.scalars(
            select(QuestionAChoixEnBase.id)
            .where(
                QuestionAChoixEnBase.dossier == dossier,
                QuestionAChoixEnBase.etat_choix == "a_proposer",
            )
            .order_by(QuestionAChoixEnBase.id)
        )
    )


class ProposeurDeChoix:
    """Propose un choix d'après le Profil. Aucune transaction n'est ouverte pendant un appel au
    LLM ou au service Dépôt."""

    def __init__(
        self,
        *,
        engine: Engine,
        socle: SocleLLM,
        depot: Depot,
        horloge: Horloge,
        prompt: Prompt | None = None,
    ):
        self._engine = engine
        self._socle = socle
        self._depot = depot
        self._horloge = horloge
        self._prompt = prompt or Prompt.charger(PROMPT)

    async def proposer(self, question_id: int, *, reprise_permise: bool = True) -> None:
        """Enregistre le Choix proposé de la Question, ou son absence ; rien si elle n'attend pas
        le modèle. Une erreur transitoire lève `ChoixAReprendre` si `reprise_permise` ; sinon,
        comme tout autre échec, elle est notée : la Question ne reste jamais en attente."""
        question = await asyncio.to_thread(self._lire, question_id)
        if question is None:
            return
        choix, trace, etat = None, None, "fait"
        try:
            choix, trace = await self._choisir(question)
        except UnexpectedModelBehavior as erreur:
            logger.warning("Question à choix %s : sortie inutilisable : %s", question_id, erreur)
        except ERREURS_TRANSITOIRES as erreur:
            if reprise_permise:
                raise ChoixAReprendre(question_id) from erreur
            logger.warning("Question à choix %s : modèle indisponible : %s", question_id, erreur)
            etat = "echec"
        except Exception:
            logger.exception("Question à choix %s : Choix proposé en échec", question_id)
            etat = "echec"
        await asyncio.to_thread(self._enregistrer, question_id, etat, choix, trace)

    async def _choisir(self, question: _Question) -> tuple[ChoixPropose | None, str | None]:
        profil = retirer_commentaires_latex(await asyncio.to_thread(self._depot.profil))
        contexte = await asyncio.to_thread(self._depot.contexte_redaction, question.dossier)
        fiches = contexte.fiches_projet
        termes = termes_pas_d_experience(contexte.claude_md)
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=SortieChoix,
            variables={
                "profil": profil.strip(),
                "fiches_projet": fiches_en_texte(fiches),
                "pas_d_experience": "\n".join(f"- {t}" for t in termes) or "(Aucun.)",
            },
            model_settings=REGLAGES,
            offre_id=question.offre_id,
            retries=RELANCES,
        )
        sources = {SOURCE_PROFIL: profil, **{f.id: f.texte for f in fiches}}

        @agent.output_validator
        def _verifiee(_: RunContext[None], sortie: SortieChoix) -> SortieChoix:
            if not sortie.options:
                return sortie
            lues = {o: _option_lue(o, question.options) for o in sortie.options}
            if inconnues := [o for o, lue in lues.items() if lue is None]:
                raise ModelRetry(
                    f"Le formulaire n'a pas ces options : {' ; '.join(inconnues)}. Recopie une "
                    "option de la liste, ou rends une liste vide."
                )
            _verifier_les_citations(sortie.citations, sources)
            retenues = list(dict.fromkeys(o for o in lues.values() if o is not None))
            return sortie.model_copy(update={"options": _de_la_plus_basse(retenues)})

        with span_de_tache(self._prompt.nom) as span:
            resultat = await agent.run(
                _message(question, self._horloge.maintenant().astimezone(PARIS).date())
            )
        return _choix(resultat.output, question, fiches), identifiant_de_trace(span)

    def _lire(self, question_id: int) -> _Question | None:
        with Session(self._engine) as session:
            ligne = session.get(QuestionAChoixEnBase, question_id)
            if ligne is None or ligne.etat_choix != "a_proposer" or not ligne.options:
                return None
            offre_id = session.get_one(DossierEnBase, ligne.dossier).offre_id
            offre = session.get(OffreCanonique, offre_id) if offre_id is not None else None
            return _Question(
                dossier=ligne.dossier,
                question=ligne.question,
                options=ligne.options,
                multiple=ligne.multiple,
                offre_id=offre.id if offre else None,
                offre=OffreVisee(
                    entreprise=offre.entreprise if offre else "",
                    intitule=offre.titre if offre else "",
                    ville=offre.ville if offre else None,
                    texte=offre.texte_retenu if offre else None,
                ),
            )

    def _enregistrer(
        self,
        question_id: int,
        etat: Literal["fait", "echec"],
        choix: ChoixPropose | None,
        trace: str | None,
    ) -> None:
        with Session(self._engine) as session, session.begin():
            ligne = session.get(QuestionAChoixEnBase, question_id, with_for_update=True)
            if ligne is None or ligne.etat_choix != "a_proposer":
                return
            ligne.etat_choix = etat
            ligne.choix = choix.model_dump(mode="json") if choix else None
            ligne.version_prompt = self._prompt.version
            ligne.modele = self._socle.nom_du_modele(self._prompt, etage=Etage.TRIAGE)
            ligne.trace = trace


def _sans_espaces(texte: str) -> str:
    return " ".join(texte.split())


def _option_lue(rendue: str, options: Sequence[str]) -> str | None:
    """L'option du formulaire que le modèle a recopiée, aux espaces près ; à la casse près aussi,
    si une seule convient (la pseudonymisation peut la changer)."""
    cherchee = _sans_espaces(rendue)
    exactes = [o for o in options if _sans_espaces(o) == cherchee]
    if exactes:
        return exactes[0]
    proches = [o for o in options if _sans_espaces(o).casefold() == cherchee.casefold()]
    return proches[0] if len(proches) == 1 else None


_MOINS_DE = re.compile(r"^(?:moins|less|under|<)")
_DUREE = re.compile(r"(\d+(?:[.,]\d+)?)")
_ANNEES = re.compile(r"\b(?:ans?|annees?|years?|yrs?)\b")
_MOIS = re.compile(r"\b(?:mois|months?)\b")


def _annees_au_moins(option: str) -> float | None:
    """La borne basse d'une durée (« 1 à 3 ans », « moins d'un an », « 6 mois »), en années ;
    `None` si l'option n'en dit pas une."""
    texte = normaliser_pour_comparaison(option).strip()
    en_annees, en_mois = _ANNEES.search(texte), _MOIS.search(texte)
    if not en_annees and not en_mois:
        return None
    if _MOINS_DE.match(texte):
        return 0
    nombre = _DUREE.search(texte)
    if nombre is None or (en_annees and en_mois):
        return None
    valeur = float(nombre[1].replace(",", "."))
    return valeur if en_annees else valeur / 12


def _de_la_plus_basse(options: list[str]) -> list[str]:
    """Des durées dans l'ordre croissant ; d'autres options gardent l'ordre du modèle."""
    bornes = {o: _annees_au_moins(o) for o in options}
    if any(b is None for b in bornes.values()):
        return options
    return sorted(options, key=lambda o: bornes[o] or 0)


_CARACTERES_CITES = 3
"""En dessous, un passage ne soutient rien."""


def _mots(texte: str) -> str:
    """Les mots du texte, sans commandes LaTeX ni ponctuation : le modèle cite « mars 2026 - août
    2026 » quand le Profil écrit `{mars 2026 -- août 2026}`."""
    lisible = texte_brut(texte.replace("{", " ").replace("}", " "))
    return f" {' '.join(re.findall(r'[^\W_]+', normaliser_pour_comparaison(lisible)))} "


def _verifier_les_citations(
    citations: Sequence[CitationDuParcours], sources: dict[str, str]
) -> None:
    """Un Choix proposé cite au moins un passage du Profil ou d'une Fiche projet, et n'en invente
    aucun."""
    if not citations:
        raise ModelRetry(
            "Aucun passage cité : cite le Profil ou une Fiche projet, ou rends une liste "
            "`options` vide."
        )
    for citation in citations:
        source = sources.get(citation.source)
        if source is None:
            raise ModelRetry(f"Source inconnue : `{citation.source}`.")
        mots = _mots(citation.extrait)
        if len(mots.replace(" ", "")) < _CARACTERES_CITES or mots not in _mots(source):
            raise ModelRetry(
                f"« {citation.extrait} » n'est pas mot pour mot dans `{citation.source}` : recopie "
                "un passage exact, ou rends une liste `options` vide."
            )


def _choix(
    sortie: SortieChoix, question: _Question, fiches: Sequence[FicheProjet]
) -> ChoixPropose | None:
    if not sortie.options:
        return None
    retenue, *autres = sortie.options
    doutes = []
    if autres:
        doutes.append(
            f"j'hésite avec {', '.join(f'« {o} »' for o in autres)}, je m'en tiens à l'option qui "
            "te prête le moins."
        )
    if question.multiple:
        doutes.append("plusieurs options sont possibles, regarde aussi les autres.")
    titres = {f.id: f"Fiche projet {f.titre}" for f in fiches}
    passages = " ; ".join(
        f"{titres.get(c.source, 'Profil')} « {_sans_espaces(c.extrait)} »" for c in sortie.citations
    )
    return ChoixPropose(
        option=retenue,
        justification=f"{sortie.justification.strip()} D'après : {passages}.".strip(),
        source="profil",
        doute=" ".join(doutes) or None,
    )


def _message(question: _Question, jour: date) -> str:
    """Le contenu variable de la requête, après le préfixe."""
    return "\n\n".join(
        [
            "## Question",
            baliser("question", question.question),
            baliser("options", "\n".join(_sans_espaces(o) for o in question.options)),
            f"Plusieurs options acceptées : {'oui' if question.multiple else 'non'}",
            f"Date du jour : {jour.isoformat()}",
            "## Offre",
            offre_balisee(question.offre, "(Texte complet indisponible.)"),
        ]
    )
