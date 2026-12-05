"""Génération des Réponses aux Questions de formulaire (#62), dans le worker.

Usage :

    generateur = GenerateurReponse(engine=..., socle=..., depot=..., horloge=...)
    question = await generateur.repondre(question_id)

Un agent (étage `redaction`) rédige la Réponse avec les mêmes garde-fous que la lettre : les
Fiches projet et le `CLAUDE.md` pour seules sources de faits, la liste « pas d'expérience » et
les interdits stylistiques, puis les vérifications déterministes (`verifier_texte_libre`) et la
Passe de vérification sur le texte rendu. Ses exemples sont les Réponses validées
(`reponses.md` du Dépôt emploi) aux questions les plus proches. La limite de caractères est
tenue par le code : une Réponse trop longue est refusée à l'agent, qui la réécrit ; après
`RELANCES` refus, la Réponse passe en échec, jamais au-delà de la limite. La lettre longue est
une Réponse qui développe la lettre du Dossier, donnée en texte.

Une erreur transitoire du fournisseur est levée telle quelle pour que le worker reprenne le
travail ; tout autre échec est noté sur la Question (statut `echec`).
"""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC
from pathlib import Path

import httpx
from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.settings import ModelSettings
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import ContexteRedaction, ReponseValidee
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache
from assistant_emploi.redaction.coherence import similarite
from assistant_emploi.redaction.formulaire import (
    QuestionLue,
    lettre_de_la_candidature,
    question_lue,
)
from assistant_emploi.redaction.lettre_texte import lettre_en_texte
from assistant_emploi.redaction.modeles import Citation, OffreVisee, TexteLibre
from assistant_emploi.redaction.models import DossierEnBase, QuestionEnBase
from assistant_emploi.redaction.passe import PasseDeVerification
from assistant_emploi.redaction.rapport import RapportPasse
from assistant_emploi.redaction.termes import termes_pas_d_experience
from assistant_emploi.redaction.verifications import verifier_texte_libre
from assistant_emploi.texte import NOMS_DE_LANGUE, detecter_langue

logger = logging.getLogger(__name__)

PROMPT_PAR_DEFAUT = Path(__file__).parent / "prompts" / "reponse_formulaire.v1.md"

NOMBRE_D_EXEMPLES = 3
"""Les Réponses validées aux questions les plus proches, données en exemples."""

RELANCES = 2
"""Les réécritures demandées à l'agent après une Réponse invalide (trop longue, vide)."""

ERREURS_TRANSITOIRES = (ModelAPIError, httpx.TransportError)

REGLAGES = ModelSettings(temperature=0)


class SortieReponse(BaseModel):
    reponse: str = Field(description="Le texte de la Réponse, brut, prêt à coller.")
    citations: list[Citation] = Field(
        default_factory=list,
        description="Les passages de Fiches projet, recopiés mot pour mot, qui soutiennent "
        "chaque affirmation factuelle de la Réponse.",
    )


class GenerateurReponse:
    """Rédige et vérifie la Réponse à une Question de formulaire. Aucune transaction n'est
    ouverte pendant un appel au LLM ou au service Dépôt."""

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
        self._prompt = prompt or Prompt.charger(PROMPT_PAR_DEFAUT)
        self._passe = PasseDeVerification(socle)

    async def repondre(self, question_id: int) -> QuestionLue:
        """Rédige, vérifie et enregistre la Réponse d'une Question « à générer » ; une Question
        dans un autre statut est rendue telle quelle."""
        question, offre_id, offre = await asyncio.to_thread(self._lire, question_id)
        if question.statut != "a_generer":
            return question
        try:
            contexte = await asyncio.to_thread(self._depot.contexte_redaction, question.dossier)
            validees = await asyncio.to_thread(self._depot.reponses_validees)
            lettre = await asyncio.to_thread(self._lettre_en_texte, question.dossier, contexte)
            texte, trace = await self._rediger(
                question, offre_id, offre, contexte, validees, lettre
            )
        except ERREURS_TRANSITOIRES:
            raise
        except Exception as erreur:
            logger.exception("Question %s : Réponse en échec", question_id)
            return await asyncio.to_thread(self._echouer, question_id, erreur)
        libre = TexteLibre(nom=f"reponse_{question_id}", texte=texte)
        rapport = verifier_texte_libre(
            libre,
            offre=offre,
            termes_interdits=termes_pas_d_experience(contexte.claude_md),
            limite=question.limite,
        )
        passe = await self._passer(question_id, contexte, libre)
        return await asyncio.to_thread(
            self._enregistrer, question_id, texte, trace, rapport.model_dump(mode="json"), passe
        )

    async def _rediger(
        self,
        question: QuestionLue,
        offre_id: int | None,
        offre: OffreVisee,
        contexte: ContexteRedaction,
        validees: Sequence[ReponseValidee],
        lettre: str | None,
    ) -> tuple[str, str | None]:
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.REDACTION,
            output_type=SortieReponse,
            variables=_variables(contexte),
            model_settings=REGLAGES,
            offre_id=offre_id,
            retries=RELANCES,
        )
        limite = question.limite

        @agent.output_validator
        def _dans_la_limite(_: RunContext[None], sortie: SortieReponse) -> SortieReponse:
            texte = sortie.reponse.strip()
            if not texte:
                raise ModelRetry("La Réponse est vide : rédige-la.")
            if limite is not None and len(texte) > limite:
                raise ModelRetry(
                    f"La Réponse fait {len(texte)} caractères : la limite du champ est de "
                    f"{limite} caractères, espaces comprises. Raccourcis-la."
                )
            return sortie.model_copy(update={"reponse": texte})

        exemples = reponses_proches(question.question, validees, dossier=question.dossier)
        with span_de_tache(self._prompt.nom) as span:
            resultat = await agent.run(_message(question, offre, lettre, exemples))
        return resultat.output.reponse, identifiant_de_trace(span)

    async def _passer(
        self, question_id: int, contexte: ContexteRedaction, texte: TexteLibre
    ) -> RapportPasse | BaseException:
        try:
            return await self._passe.verifier(
                textes_libres=[texte], fiches=contexte.fiches_projet, claude_md=contexte.claude_md
            )
        except Exception as erreur:
            logger.exception("Question %s : Passe de vérification en échec", question_id)
            return erreur

    def _lettre_en_texte(self, dossier: str, contexte: ContexteRedaction) -> str | None:
        lettre = lettre_de_la_candidature(self._depot, dossier)
        if lettre is None:
            return None
        return lettre_en_texte(
            lettre, contexte.template_lettre.tex, self._depot.coordonnees().macros
        )

    # --- la base ---------------------------------------------------------------------------

    def _lire(self, question_id: int) -> tuple[QuestionLue, int | None, OffreVisee]:
        with Session(self._engine) as session:
            ligne = session.get_one(QuestionEnBase, question_id)
            dossier = session.get_one(DossierEnBase, ligne.dossier)
            offre = session.get_one(OffreCanonique, dossier.offre_id) if dossier.offre_id else None
            texte = offre.texte_le_plus_long if offre else None
            langue = (
                (detecter_langue(ligne.question) if ligne.nature == "question" else None)
                or dossier.langue
                or (detecter_langue(texte) if texte else None)
                or "fr"
            )
            return (
                question_lue(ligne),
                dossier.offre_id,
                OffreVisee(
                    entreprise=offre.entreprise if offre else "",
                    intitule=offre.titre if offre else "",
                    ville=offre.ville if offre else None,
                    langue=langue,
                    texte=texte,
                ),
            )

    def _enregistrer(
        self,
        question_id: int,
        texte: str,
        trace: str | None,
        rapport: dict,
        passe: RapportPasse | BaseException,
    ) -> QuestionLue:
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(QuestionEnBase, question_id, with_for_update=True)
            ligne.statut = "generee"
            ligne.reponse = texte
            ligne.erreur = None
            ligne.rapport = rapport
            if isinstance(passe, BaseException):
                ligne.passe = None
                ligne.erreur_passe = _cause(passe)
            else:
                ligne.passe = passe.model_dump(mode="json")
                ligne.erreur_passe = None
            ligne.version_prompt = self._prompt.version
            ligne.modele = self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION)
            ligne.trace = trace
            ligne.generee_le = self._horloge.maintenant().astimezone(UTC)
            return question_lue(ligne)

    def _echouer(self, question_id: int, erreur: BaseException) -> QuestionLue:
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(QuestionEnBase, question_id, with_for_update=True)
            ligne.statut = "echec"
            ligne.reponse = None
            ligne.erreur = _cause(erreur)
            return question_lue(ligne)


def reponses_proches(
    question: str, validees: Sequence[ReponseValidee], *, dossier: str
) -> list[ReponseValidee]:
    """Les Réponses validées aux questions les plus proches de `question` (mots communs),
    sans celle de la même question dans la même Candidature."""
    candidates = [
        (similarite(question, r.question), r)
        for r in validees
        if not (r.dossier == dossier and r.question == question)
    ]
    retenues = sorted((c for c in candidates if c[0] > 0), key=lambda c: c[0], reverse=True)
    return [r for _, r in retenues[:NOMBRE_D_EXEMPLES]]


def _variables(contexte: ContexteRedaction) -> dict[str, str]:
    return {
        "claude_md": contexte.claude_md.strip(),
        "fiches_projet": "\n\n".join(
            f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
            for fiche in contexte.fiches_projet
        ),
    }


def _message(
    question: QuestionLue,
    offre: OffreVisee,
    lettre: str | None,
    exemples: Sequence[ReponseValidee],
) -> str:
    """Le contenu variable de la requête, après le préfixe : la Question, l'Offre, la lettre
    du Dossier et les exemples."""
    assert offre.langue is not None
    limite = f"{question.limite} caractères" if question.limite else "aucune"
    lignes = [
        f"## {'Lettre longue demandée' if question.nature == 'lettre_longue' else 'Question'}",
        "",
        question.question,
        "",
        f"Limite de caractères : {limite}",
        f"Langue de la Réponse : {NOMS_DE_LANGUE[offre.langue]}",
        "",
        "## Offre",
        "",
        f"Intitulé : {offre.intitule}",
        f"Entreprise : {offre.entreprise}",
        f"Lieu : {offre.ville or 'inconnu'}",
        "",
        offre.texte or "(Texte complet indisponible.)",
        "",
        "## Lettre du Dossier",
        "",
        lettre or "(Pas encore écrite.)",
        "",
        "## Réponses validées à des questions proches (exemples de style)",
        "",
    ]
    if exemples:
        lignes += [f"### {r.question}\n\n{r.reponse}\n" for r in exemples]
    else:
        lignes.append("(Aucune.)")
    return "\n".join(lignes)


def _cause(erreur: BaseException) -> str:
    return f"{type(erreur).__name__} : {erreur}"[:2000]
