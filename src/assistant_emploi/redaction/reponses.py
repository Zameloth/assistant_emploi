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

Le texte rédigé (ou retouché par Théo) passe en `a_verifier` : les vérifications
déterministes (`verifier_texte_libre`) et la Passe de vérification portent sur lui, puis la
Réponse attend la validation de Théo (`generee`). Chaque écriture n'a lieu que si la demande
n'a pas changé entre-temps (une régénération, une retouche) : le travail d'une demande plus
ancienne n'enregistre rien.

Une erreur transitoire du fournisseur, pendant la rédaction ou la passe, fait reprendre le
travail par le worker (`ReponseAReprendre`) tant que `REPRISES_DU_FOURNISSEUR` le permet ; au-delà,
la Réponse passe en échec (ou reste sans passe, ce qui bloque sa validation). Tout autre échec
est noté sur la Question.
"""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import ContexteRedaction, ReponseValidee
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.pseudonymes import en_clair
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache
from assistant_emploi.redaction.coherence import similarite
from assistant_emploi.redaction.formulaire import QuestionLue, meme_question, question_lue
from assistant_emploi.redaction.generation import (
    ERREURS_TRANSITOIRES,
    REGLAGES,
    REPRISES_DU_FOURNISSEUR,
    cause,
    fiches_en_texte,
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

PROMPT_PAR_DEFAUT = Path(__file__).parent / "prompts" / "reponse_formulaire.v2.md"

NOMBRE_D_EXEMPLES = 3
"""Les Réponses validées aux questions les plus proches, données en exemples."""

RELANCES = 2
"""Les réécritures demandées à l'agent après une Réponse invalide (trop longue, vide)."""


class ReponseAReprendre(RuntimeError):
    """Le fournisseur a fait défaut : le worker reprend le travail de la Question."""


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
        """Rédige la Réponse d'une Question « à générer », puis vérifie le texte d'une Question
        « à vérifier » (rédigé ou retouché) ; une Question dans un autre statut est rendue
        telle quelle. Lève `ReponseAReprendre` pour que le worker reprenne le travail."""
        lue, demande, offre_id, offre = await asyncio.to_thread(self._lire, question_id)
        if lue.statut == "a_generer":
            lue = await self._rediger_et_enregistrer(lue, demande, offre_id, offre)
        if lue.statut == "a_verifier":
            lue = await self._verifier(lue, demande, offre)
        return lue

    async def _rediger_et_enregistrer(
        self, question: QuestionLue, demande: int, offre_id: int | None, offre: OffreVisee
    ) -> QuestionLue:
        try:
            contexte = await asyncio.to_thread(self._depot.contexte_redaction, question.dossier)
            validees = await asyncio.to_thread(self._depot.reponses_validees)
            lettre = await asyncio.to_thread(self._lettre_en_texte, question.dossier)
            texte, trace = await self._rediger(
                question, offre_id, offre, contexte, validees, lettre
            )
        except ERREURS_TRANSITOIRES as erreur:
            return await self._reprendre(question.id, demande, erreur, echec=True)
        except Exception as erreur:
            logger.exception("Question %s : Réponse en échec", question.id)
            return await asyncio.to_thread(self._echouer, question.id, demande, erreur)
        return await asyncio.to_thread(
            self._enregistrer_le_texte, question.id, demande, texte, trace
        )

    async def _verifier(
        self, question: QuestionLue, demande: int, offre: OffreVisee
    ) -> QuestionLue:
        assert question.reponse is not None
        contexte = await asyncio.to_thread(self._depot.contexte_redaction, question.dossier)
        libre = TexteLibre(nom=f"reponse_{question.id}", texte=question.reponse)
        rapport = verifier_texte_libre(
            libre,
            offre=offre,
            termes_interdits=termes_pas_d_experience(contexte.claude_md),
            limite=question.limite,
        ).model_dump(mode="json")
        try:
            passe = await self._passe.verifier(
                textes_libres=[libre],
                fiches=contexte.fiches_projet,
                claude_md=contexte.claude_md,
                offre=offre.texte or "",
            )
        except ERREURS_TRANSITOIRES as erreur:
            await asyncio.to_thread(
                self._enregistrer_la_verification,
                question.id,
                demande,
                rapport,
                erreur,
                garder=True,
            )
            return await self._reprendre(question.id, demande, erreur, echec=False)
        except Exception as erreur:
            logger.exception("Question %s : Passe de vérification en échec", question.id)
            passe = erreur
        return await asyncio.to_thread(
            self._enregistrer_la_verification, question.id, demande, rapport, passe
        )

    async def _reprendre(
        self, question_id: int, demande: int, erreur: BaseException, *, echec: bool
    ) -> QuestionLue:
        """Après une erreur transitoire : une reprise par le worker si la demande en a encore,
        sinon la Réponse passe en échec (rédaction) ou reste sans passe (vérification)."""
        reprendre = await asyncio.to_thread(self._compter_une_reprise, question_id, demande)
        if reprendre:
            raise ReponseAReprendre(question_id) from erreur
        if echec:
            return await asyncio.to_thread(self._echouer, question_id, demande, erreur)
        return await asyncio.to_thread(
            self._enregistrer_la_verification,
            question_id,
            demande,
            None,
            erreur,
            garder=True,
            fin=True,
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

    def _lettre_en_texte(self, dossier: str) -> str | None:
        lettre = self._depot.lettre_de_candidature(dossier)
        if lettre is None:
            return None
        return lettre_en_texte(lettre.tex, lettre.template_tex, self._depot.coordonnees().macros)

    # --- la base ---------------------------------------------------------------------------

    def _lire(self, question_id: int) -> tuple[QuestionLue, int, int | None, OffreVisee]:
        with Session(self._engine) as session:
            ligne = session.get_one(QuestionEnBase, question_id)
            dossier = session.get_one(DossierEnBase, ligne.dossier)
            offre = session.get_one(OffreCanonique, dossier.offre_id) if dossier.offre_id else None
            texte = offre.texte_retenu if offre else None
            langue = (
                (detecter_langue(ligne.question) if ligne.nature == "question" else None)
                or dossier.langue
                or (detecter_langue(texte) if texte else None)
                or "fr"
            )
            return (
                question_lue(session, ligne),
                ligne.demande,
                dossier.offre_id,
                OffreVisee(
                    entreprise=offre.entreprise if offre else "",
                    intitule=offre.titre if offre else "",
                    ville=offre.ville if offre else None,
                    langue=langue,
                    texte=texte,
                ),
            )

    def _ecrire(self, question_id: int, demande: int, statut: str, ecrire) -> QuestionLue:
        """Sous FOR UPDATE, `ecrire(ligne)` si la Question est encore dans `statut` pour la même
        demande ; sinon rien, et la Question est rendue telle qu'elle est."""
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(QuestionEnBase, question_id, with_for_update=True)
            if ligne.demande == demande and ligne.statut == statut:
                ecrire(ligne)
                session.flush()
            return question_lue(session, ligne)

    def _enregistrer_le_texte(
        self, question_id: int, demande: int, texte: str, trace: str | None
    ) -> QuestionLue:
        def ecrire(ligne: QuestionEnBase) -> None:
            ligne.statut = "a_verifier"
            ligne.reponse = texte
            ligne.premier_jet = texte
            ligne.erreur = None
            ligne.version_prompt = self._prompt.version
            ligne.modele = self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION)
            ligne.trace = trace
            ligne.generee_le = self._horloge.maintenant().astimezone(UTC)

        return self._ecrire(question_id, demande, "a_generer", ecrire)

    def _enregistrer_la_verification(
        self,
        question_id: int,
        demande: int,
        rapport: dict | None,
        passe: RapportPasse | BaseException,
        *,
        garder: bool = False,
        fin: bool = False,
    ) -> QuestionLue:
        """Les rapports du texte actuel. `garder` : la passe a échoué de façon transitoire, la
        Question reste à vérifier pour la reprise ; `fin` : sans reprise restante, elle attend
        Théo, sans passe (ce qui bloque sa validation)."""

        def ecrire(ligne: QuestionEnBase) -> None:
            if rapport is not None:
                ligne.rapport = rapport
            if isinstance(passe, BaseException):
                ligne.passe = None
                ligne.erreur_passe = cause(passe)
            else:
                ligne.passe = passe.model_dump(mode="json")
                ligne.erreur_passe = None
            if not garder or fin:
                ligne.statut = "generee"

        return self._ecrire(question_id, demande, "a_verifier", ecrire)

    def _compter_une_reprise(self, question_id: int, demande: int) -> bool:
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(QuestionEnBase, question_id, with_for_update=True)
            if ligne.demande != demande or ligne.reprises >= REPRISES_DU_FOURNISSEUR:
                return False
            ligne.reprises += 1
            return True

    def _echouer(self, question_id: int, demande: int, erreur: BaseException) -> QuestionLue:
        def ecrire(ligne: QuestionEnBase) -> None:
            ligne.statut = "echec"
            ligne.reponse = None
            ligne.erreur = cause(erreur)

        return self._ecrire(question_id, demande, "a_generer", ecrire)


def reponses_proches(
    question: str, validees: Sequence[ReponseValidee], *, dossier: str
) -> list[ReponseValidee]:
    """Les Réponses validées aux questions les plus proches de `question` (mots communs),
    sans celle de la même question (aux espaces et à la casse près) dans la même Candidature :
    une Réponse n'est pas son propre exemple."""
    candidates = [
        (similarite(question, r.question), r)
        for r in validees
        if not (r.dossier == dossier and meme_question(r.question, question))
    ]
    retenues = sorted((c for c in candidates if c[0] > 0), key=lambda c: c[0], reverse=True)
    return [r for _, r in retenues[:NOMBRE_D_EXEMPLES]]


def _variables(contexte: ContexteRedaction) -> dict[str, str]:
    return {
        "claude_md": contexte.claude_md.strip(),
        "fiches_projet": fiches_en_texte(contexte.fiches_projet),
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
        f"Intitulé : {en_clair(offre.intitule)}",
        f"Entreprise : {en_clair(offre.entreprise or 'inconnue')}",
        f"Lieu : {en_clair(offre.ville or 'inconnu')}",
        "",
        en_clair(offre.texte or "(Texte complet indisponible.)"),
        "",
        "## Lettre du Dossier",
        "",
        lettre or "(Pas encore écrite.)",
        "",
        "## Réponses validées à des questions proches (exemples de style)",
        "",
    ]
    if question.retour:
        lignes = [
            "## Retour de Théo sur la Réponse précédente",
            "",
            question.retour,
            "",
            "Réponse précédente :",
            "",
            question.reponse or "(Aucune.)",
            "",
            *lignes,
        ]
    if exemples:
        lignes += [f"### {r.question}\n\n{r.reponse}\n" for r in exemples]
    else:
        lignes.append("(Aucune.)")
    return "\n".join(lignes)
