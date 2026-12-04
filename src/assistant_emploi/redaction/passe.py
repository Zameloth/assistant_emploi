"""La Passe de vérification (#59), lancée après chaque génération ou édition du Dossier.

Usage :

    passe = PasseDeVerification(socle)
    rapport = await passe.verifier(lettre_tex=..., cv_tex=..., textes_libres=[...],
                                   fiches=contexte.fiches_projet, claude_md=contexte.claude_md)

Un agent (étage `redaction`) extrait chaque affirmation factuelle de la lettre, de l'accroche du
CV et des textes libres (Réponses, lettre longue), la rattache au passage d'une Fiche projet
qui la soutient et lui donne un statut. Le code localise ensuite chaque affirmation et passe
ses citations à la vérification déterministe. La passe signale sans bloquer ni réécrire.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai.settings import ModelSettings

from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.depot.fichiers import FicheProjet
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache
from assistant_emploi.redaction.latex import analyser_source, texte_brut
from assistant_emploi.redaction.modeles import TexteLibre
from assistant_emploi.redaction.rapport import (
    Affirmation,
    Document,
    RapportPasse,
    StatutAffirmation,
)
from assistant_emploi.redaction.termes import termes_pas_d_experience, termes_presents

PROMPT_PAR_DEFAUT = Path(__file__).parent / "prompts" / "passe_verification.v1.md"

MACROS_VERIFIEES: dict[Document, tuple[str, ...]] = {
    "lettre": ("accroche", "valeur", "motivation", "conclusion"),
    "cv": ("cvaccroche",),
}
"""Les macros de prose écrites par l'agent, dans l'ordre de lecture du document."""

SOURCE_CLAUDE_MD = "CLAUDE.md"
"""Le `fiche_id` d'un passage tiré du `CLAUDE.md`, l'autre source de faits (#8)."""

REGLAGES = ModelSettings(temperature=0)

_ECHAPPEMENT = re.compile(r"\\([%&$#_])")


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


@dataclass(frozen=True)
class _TexteVerifie:
    """Un texte du Dossier soumis à la passe, avec son emplacement."""

    document: Document
    texte: str
    macro: str | None = None
    texte_libre: str | None = None

    @property
    def emplacement(self) -> str:
        return f"{self.document}/{self.macro or self.texte_libre}"


class PasseDeVerification:
    def __init__(self, socle: SocleLLM, prompt: Prompt | None = None):
        self._socle = socle
        self._prompt = prompt or Prompt.charger(PROMPT_PAR_DEFAUT)

    async def verifier(
        self,
        *,
        fiches: Sequence[FicheProjet],
        claude_md: str,
        lettre_tex: str = "",
        cv_tex: str = "",
        textes_libres: Sequence[TexteLibre] = (),
    ) -> RapportPasse:
        """Le rapport de la passe sur les textes écrits par l'agent (jamais les templates)."""
        textes = _textes_verifies(lettre_tex, cv_tex, textes_libres)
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
            resultat = await agent.run(_message(textes))
            rapport = RapportPasse(
                affirmations=[
                    constats.appliquer(_affirmation(e, par_emplacement.get(e.emplacement)))
                    for e in resultat.output.affirmations
                ],
                version_prompt=self._prompt.version,
                modele=self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION),
                trace=identifiant_de_trace(span),
            )
            # Le taux suivi en live (#14) : lisible et filtrable dans Langfuse.
            span.set_attribute("langfuse.trace.metadata.taux_non_etayees", rapport.taux_non_etayees)
            span.set_attribute("langfuse.trace.metadata.signalements", len(rapport.signalements))
            span.set_attribute("langfuse.trace.metadata.affirmations", len(rapport.affirmations))
        return rapport


def _textes_verifies(
    lettre_tex: str, cv_tex: str, textes_libres: Sequence[TexteLibre]
) -> list[_TexteVerifie]:
    textes = []
    for document, source in (("lettre", lettre_tex), ("cv", cv_tex)):
        macros = {m.nom: m.valeur for m in analyser_source(source).macros}
        for nom in MACROS_VERIFIEES[document]:
            if valeur := macros.get(nom, "").strip():
                textes.append(_TexteVerifie(document, _lisible(valeur), macro=nom))
    textes.extend(
        _TexteVerifie("texte_libre", t.texte.strip(), texte_libre=t.nom)
        for t in textes_libres
        if t.texte.strip()
    )
    return textes


def _lisible(valeur: str) -> str:
    return texte_brut(_ECHAPPEMENT.sub(r"\1", valeur))


def _variables(fiches: Sequence[FicheProjet], claude_md: str) -> dict[str, str]:
    return {
        "claude_md": claude_md.strip(),
        "fiches_projet": "\n\n".join(
            f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
            for fiche in fiches
        ),
    }


def _message(textes: list[_TexteVerifie]) -> str:
    if not textes:
        return "(Aucun texte à vérifier.)"
    return "\n\n".join(f"[{t.emplacement}]\n{t.texte}" for t in textes)


def _affirmation(extraite: AffirmationExtraite, texte: _TexteVerifie | None) -> Affirmation:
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

    def appliquer(self, affirmation: Affirmation) -> Affirmation:
        """La liste « pas d'expérience », puis la citation d'une affirmation étayée : la
        source citée existe, et le passage s'y retrouve mot pour mot."""
        if affirmation.statut != StatutAffirmation.INTERDITE and (
            termes := termes_presents(self.termes_interdits, affirmation.affirmation)
        ):
            return _requalifier(
                affirmation,
                StatutAffirmation.INTERDITE,
                "terme_interdit",
                f"« {termes[0]} » figure dans la liste « pas d'expérience ».",
            )
        if affirmation.statut != StatutAffirmation.ETAYEE:
            return affirmation
        if affirmation.fiche_id is None or not affirmation.passage:
            return _requalifier(
                affirmation,
                StatutAffirmation.NON_ETAYEE,
                "citation_absente",
                "Aucun passage de Fiche projet n'est cité à l'appui.",
            )
        source = self.sources.get(affirmation.fiche_id)
        if source is None:
            return _requalifier(
                affirmation,
                StatutAffirmation.NON_ETAYEE,
                "fiche_inconnue",
                f"La Fiche projet « {affirmation.fiche_id} » n'existe pas.",
            )
        if citations_introuvables([affirmation.passage], source):
            return _requalifier(
                affirmation,
                StatutAffirmation.NON_ETAYEE,
                "citation_introuvable",
                f"Le passage cité ne figure pas mot pour mot dans « {affirmation.fiche_id} ».",
            )
        return affirmation


def _requalifier(
    affirmation: Affirmation, statut: StatutAffirmation, code: str, motif: str
) -> Affirmation:
    return affirmation.model_copy(update={"statut": statut, "code": code, "motif": motif})
