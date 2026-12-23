"""La Passe de vérification (#59), lancée après chaque génération ou édition du Dossier.

Usage :

    passe = PasseDeVerification(socle)
    rapport = await passe.verifier(lettre_tex=..., cv_tex=..., textes_libres=[...],
                                   fiches=contexte.fiches_projet, claude_md=contexte.claude_md)

Un agent (étage `redaction`) extrait chaque affirmation factuelle de la lettre, de l'accroche du
CV et des textes libres (Réponses, lettre longue), la rattache au passage d'une Fiche projet
qui la soutient et lui donne un statut. Le code rattache ensuite chaque affirmation à son
texte, vérifie qu'elle y figure, passe ses citations à la vérification déterministe et
applique la liste « pas d'expérience » (`_Constats`). La passe signale sans bloquer ni
réécrire. Sans texte à vérifier, elle rend un rapport vide sans appeler le modèle.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai.settings import ModelSettings

from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.depot.fichiers import FicheProjet
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.balises import baliser
from assistant_emploi.llm.pseudonymes import en_clair, recruteurs_de
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache
from assistant_emploi.redaction.latex import analyser_source
from assistant_emploi.redaction.modeles import TexteLibre
from assistant_emploi.redaction.pieges_anti_ia import pieges_anti_ia
from assistant_emploi.redaction.rapport import (
    Affirmation,
    RapportPasse,
    StatutAffirmation,
)
from assistant_emploi.redaction.termes import occurrences_de_termes, termes_pas_d_experience
from assistant_emploi.redaction.verifications import (
    TexteAgent,
    constat_de_citation,
    textes_agent,
)

PROMPT_PAR_DEFAUT = Path(__file__).parent / "prompts" / "passe_verification.v3.md"

SOURCE_CLAUDE_MD = "CLAUDE.md"
"""Le `fiche_id` d'un passage tiré du `CLAUDE.md`, l'autre source de faits (#8)."""

REGLAGES = ModelSettings(temperature=0)


class AffirmationExtraite(BaseModel):
    emplacement: str = Field(description="L'identifiant du texte, tel que donné entre crochets.")
    affirmation: str = Field(description="Le fragment du texte, recopié mot pour mot.")
    fiche_id: str | None = Field(
        default=None, description="L'identifiant de la Fiche projet, ou `CLAUDE.md`."
    )
    passage: str | None = Field(default=None, description="Le passage, recopié mot pour mot.")
    statut: Literal["etayee", "non_etayee", "interdite"]
    motif: str = ""


class SortiePasse(BaseModel):
    affirmations: list[AffirmationExtraite]


class PasseDeVerification:
    def __init__(self, socle: SocleLLM, prompt: Prompt | None = None):
        self._socle = socle
        self._prompt = prompt or Prompt.charger(PROMPT_PAR_DEFAUT)

    @property
    def prompt(self) -> Prompt:
        return self._prompt

    @property
    def version_prompt(self) -> str:
        return self._prompt.version

    async def verifier(
        self,
        *,
        fiches: Sequence[FicheProjet],
        claude_md: str,
        lettre_tex: str = "",
        cv_tex: str = "",
        textes_libres: Sequence[TexteLibre] = (),
        offre: str = "",
    ) -> RapportPasse:
        """Le rapport de la passe sur les textes écrits par l'agent (jamais les templates).
        `offre`, le texte de l'Offre visée, ne part pas : le Socle LLM y reconnaît le recruteur,
        pour le masquer dans les textes relus (#120). Seuls ses Pièges anti-IA partent, pour que
        la passe signale un texte qui leur obéit (#121)."""
        textes = _textes_verifies(lettre_tex, cv_tex, textes_libres)
        modele = self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION)
        if not textes:
            return RapportPasse(affirmations=[], version_prompt=self._prompt.version, modele=modele)
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.REDACTION,
            output_type=SortiePasse,
            variables=_variables(fiches, claude_md),
            model_settings=REGLAGES,
        )
        constats = _Constats(
            sources={fiche.id: fiche.texte for fiche in fiches} | {SOURCE_CLAUDE_MD: claude_md},
            termes_interdits=termes_pas_d_experience(claude_md),
        )
        par_emplacement = {t.emplacement: t for t in textes}
        with span_de_tache(self._prompt.nom) as span:
            resultat = await agent.run(
                recruteurs_de(offre) + _message(textes, pieges_anti_ia(offre))
            )
            rapport = RapportPasse(
                affirmations=[
                    constats.appliquer(_affirmation(e, texte), texte)
                    for e in resultat.output.affirmations
                    for texte in (par_emplacement.get(e.emplacement),)
                ],
                version_prompt=self._prompt.version,
                modele=modele,
                trace=identifiant_de_trace(span),
            )
            # Le taux suivi en live (#14) : lisible et filtrable dans Langfuse.
            span.set_attribute("langfuse.trace.metadata.taux_non_etayees", rapport.taux_non_etayees)
            span.set_attribute("langfuse.trace.metadata.signalements", len(rapport.signalements))
            span.set_attribute("langfuse.trace.metadata.affirmations", len(rapport.affirmations))
        return rapport


def _textes_verifies(
    lettre_tex: str, cv_tex: str, textes_libres: Sequence[TexteLibre]
) -> list[TexteAgent]:
    """Les textes de prose écrits par l'agent, non vides : ceux qui portent des faits."""
    analyses = {"lettre": analyser_source(lettre_tex), "cv": analyser_source(cv_tex)}
    return [t for t in textes_agent(analyses, textes_libres) if t.prose and t.lisible]


def _variables(fiches: Sequence[FicheProjet], claude_md: str) -> dict[str, str]:
    return {
        "claude_md": claude_md.strip(),
        "fiches_projet": "\n\n".join(
            f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
            for fiche in fiches
        ),
    }


def _message(textes: list[TexteAgent], pieges: list[str]) -> str:
    """Les textes à relire, puis les Pièges anti-IA de l'Offre s'il y en a (#121) : tous du
    contenu tiers, entre leurs balises."""
    message = baliser("textes", "\n\n".join(f"[{t.emplacement}]\n{t.lisible}" for t in textes))
    if pieges:
        consignes = en_clair("\n".join(f"- {piege}" for piege in pieges))
        message += "\n\n## Pièges anti-IA repérés dans l'Offre\n\n" + baliser(
            "pieges_anti_ia", consignes
        )
    return message


def _affirmation(extraite: AffirmationExtraite, texte: TexteAgent | None) -> Affirmation:
    emplacement = extraite.emplacement
    return Affirmation(
        id=hashlib.sha256(f"{emplacement}\n{extraite.affirmation}".encode()).hexdigest()[:12],
        affirmation=extraite.affirmation,
        fiche_id=extraite.fiche_id or None,
        passage=extraite.passage or None,
        statut=StatutAffirmation(extraite.statut),
        motif=extraite.motif,
        document=texte.document if texte else None,
        macro=texte.macro if texte else None,
        texte_libre=texte.texte_libre if texte else None,
    )


@dataclass(frozen=True)
class _Constats:
    """Ce que le code vérifie seul sur chaque affirmation, après le modèle."""

    sources: dict[str, str]
    termes_interdits: list[str]

    def appliquer(self, affirmation: Affirmation, texte: TexteAgent | None) -> Affirmation:
        """Un seul constat par affirmation, le premier qui s'applique dans cet ordre :

        1. la liste « pas d'expérience » : l'affirmation devient interdite, sauf si chaque
           mention est une négation honnête (#86, `occurrences_de_termes`) : le statut du
           modèle reste, la Passe ne refuse pas « je n'ai jamais utilisé X » ;
        2. la citation d'une affirmation étayée : absente, ou introuvable mot pour mot dans sa
           source, l'affirmation devient non étayée ;
        3. le passage cité à l'appui d'un signalement (la mise en garde, la source que
           l'affirmation contredit) : introuvable, le statut reste, le code le dit ;
        4. la localisation : l'emplacement donné par le modèle n'existe pas, ou le fragment
           ne figure pas dans son texte ; le statut reste, le code le dit.
        """
        if affirmation.statut != StatutAffirmation.INTERDITE and (
            affirmees := [
                o
                for o in occurrences_de_termes(self.termes_interdits, affirmation.affirmation)
                if not o.nie
            ]
        ):
            return _requalifier(
                affirmation,
                StatutAffirmation.INTERDITE,
                "terme_interdit",
                f"« {affirmees[0].terme} » figure dans la liste « pas d'expérience ».",
            )
        if affirmation.statut == StatutAffirmation.ETAYEE:
            if affirmation.fiche_id is None or not affirmation.passage:
                return _requalifier(
                    affirmation,
                    StatutAffirmation.NON_ETAYEE,
                    "citation_absente",
                    "Aucun passage de Fiche projet n'est cité à l'appui.",
                )
            if constat := constat_de_citation(
                affirmation.fiche_id, affirmation.passage, self.sources
            ):
                return _requalifier(affirmation, StatutAffirmation.NON_ETAYEE, *constat)
        elif (
            affirmation.fiche_id is not None
            and affirmation.passage
            and (
                constat := constat_de_citation(
                    affirmation.fiche_id, affirmation.passage, self.sources
                )
            )
        ):
            return affirmation.model_copy(update={"code": constat[0]})
        if texte is None:
            return affirmation.model_copy(update={"code": "emplacement_inconnu"})
        if citations_introuvables([affirmation.affirmation], texte.lisible):
            return affirmation.model_copy(update={"code": "affirmation_introuvable"})
        return affirmation


def _requalifier(
    affirmation: Affirmation, statut: StatutAffirmation, code: str, motif: str
) -> Affirmation:
    return affirmation.model_copy(update={"statut": statut, "code": code, "motif": motif})
