"""Génération du Dossier de candidature, dans le worker dès « Je postule » (#58).

Usage :

    generateur = GenerateurDossier.depuis_reglages(Settings(), engine)
    dossier = await generateur.generer("Lumen-Analytics_2026-12-04")

L'agent (étage `redaction`) écrit la Variante CV et la lettre en brouillon par les outils MCP
d'écriture du service Dépôt, sans commit, et peut les compiler pour les corriger. Le code
compile ensuite les brouillons, lance les vérifications déterministes et enregistre le Dossier
« prêt à relire », avec l'horodatage du SLO. Le premier jet est la sortie de l'agent, gardée
dans sa trace Langfuse ; les modifications de fichiers de contenu qu'il propose sont stockées
à part avec leur diff, jamais écrites dans le Dépôt.
"""

import asyncio
import difflib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import AbstractToolset
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import derniere_adequation
from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.vocabulaire import Contrat
from assistant_emploi.config import Settings
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import ContenuCv, FicheProjet, LettreValidee
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.service import envoyer_a_tous
from assistant_emploi.redaction.dossier import DossierLu, lire_dossier
from assistant_emploi.redaction.latex import analyser_source, texte_brut
from assistant_emploi.redaction.modeles import Citation, EntreeVerification, OffreVisee
from assistant_emploi.redaction.models import DossierEnBase, ModificationDeContenu
from assistant_emploi.redaction.termes import termes_pas_d_experience
from assistant_emploi.redaction.verifications import verifier_redaction
from assistant_emploi.texte import Langue, detecter_langue
from assistant_emploi.worker.depot_mcp import toolset_redaction

logger = logging.getLogger(__name__)

DOSSIER_PROMPTS = Path(__file__).parent / "prompts"
PROMPT_PAR_DEFAUT = DOSSIER_PROMPTS / "redaction_dossier.v1.md"

NOMBRE_D_EXEMPLES = 3
"""Les lettres validées les plus récentes données en exemples de style (#8 : 2 ou 3)."""

REGLAGES = ModelSettings(temperature=0)

_MOIS = {
    "fr": (
        "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre",
    ),
    "en": (
        "January", "February", "March", "April", "May", "June", "July", "August", "September",
        "October", "November", "December",
    ),
}  # fmt: skip


class CandidatureSansDossier(LookupError):
    """« Je postule » n'a pas été enregistré pour cette Candidature."""


class AdequationEnAttente(RuntimeError):
    """L'Adéquation de l'Offre n'est pas terminée : son texte complet et son contrat manquent
    encore. Le travail est repris plus tard."""


class ModificationProposee(BaseModel):
    fichier: str = Field(description="Le fichier de contenu visé, sans `.tex` (`fr_content`).")
    avant: str = Field(description="Le passage actuel, recopié mot pour mot.")
    apres: str = Field(description="Le passage proposé à sa place.")
    justification: str


class SortieRedaction(BaseModel):
    """Ce que l'agent rend une fois les brouillons écrits et compilés."""

    justifications: dict[str, str] = Field(
        default_factory=dict,
        description="Pour chaque macro `accroche`, `valeur` ou `conclusion` surchargée : "
        "la raison.",
    )
    citations: list[Citation] = Field(
        default_factory=list,
        description="Les passages de Fiches projet, recopiés mot pour mot, qui soutiennent "
        "chaque affirmation factuelle de la lettre et de l'accroche.",
    )
    modifications_de_contenu: list[ModificationProposee] = Field(default_factory=list)


@dataclass(frozen=True)
class _Offre:
    id: int
    intitule: str
    entreprise: str
    ville: str
    texte: str | None
    langue: Langue
    contrat: Contrat | None


class GenerateurDossier:
    """Génère le Dossier de candidature d'une Candidature « en préparation ».

    Aucune transaction n'est ouverte pendant un appel au LLM ou au service Dépôt.
    """

    def __init__(
        self,
        *,
        engine: Engine,
        socle: SocleLLM,
        depot: Depot,
        toolset: AbstractToolset,
        horloge: Horloge,
        push: Push | None = None,
        prompt: Prompt | None = None,
    ):
        self._engine = engine
        self._socle = socle
        self._depot = depot
        self._toolset = toolset
        self._horloge = horloge
        self._push = push
        self._prompt = prompt or Prompt.charger(PROMPT_PAR_DEFAUT)

    @classmethod
    def depuis_reglages(
        cls, reglages: Settings, engine: Engine, push: Push | None = None
    ) -> "GenerateurDossier":
        """Le générateur de production : socle LLM selon `LLM_MODE`, service Dépôt des
        réglages (API interne et façade MCP), horloge réelle."""
        return cls(
            engine=engine,
            socle=SocleLLM.depuis_reglages(reglages, engine),
            depot=client_depot(reglages),
            toolset=toolset_redaction(reglages),
            horloge=HorlogeReelle(),
            push=push,
        )

    async def generer(self, dossier: str) -> DossierLu:
        """Rédige, compile et vérifie le Dossier, puis l'enregistre « prêt à relire ».

        Lève `CandidatureSansDossier` sans « Je postule » enregistré, `AdequationEnAttente`
        tant que l'Adéquation de l'Offre n'est pas terminée.
        """
        offre = await asyncio.to_thread(self._offre, dossier)
        claude_md, fiches, contenus, lettres = await asyncio.gather(
            asyncio.to_thread(self._depot.claude_md),
            asyncio.to_thread(self._depot.fiches_projet),
            asyncio.to_thread(self._depot.contenus_cv),
            asyncio.to_thread(self._depot.lettres_validees),
        )
        contenus = [c for c in contenus if c.langue == offre.langue]
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.REDACTION,
            output_type=SortieRedaction,
            variables={
                "claude_md": claude_md.strip(),
                "fiches_projet": _fiches_projet(fiches),
                "contenus_cv": _contenus_cv(contenus),
                "exemples": _exemples(lettres, offre.entreprise),
            },
            model_settings=REGLAGES,
            offre_id=offre.id,
            toolsets=[self._toolset],
        )
        jour = self._horloge.aujourd_hui()
        sortie = (await agent.run(_message(dossier, offre, jour))).output

        compilations = await asyncio.to_thread(self._depot.compiler_brouillons, dossier)
        brouillons = await asyncio.to_thread(self._depot.brouillons, dossier)
        rapport = verifier_redaction(
            EntreeVerification(
                offre=OffreVisee(
                    entreprise=offre.entreprise,
                    intitule=offre.intitule,
                    langue=offre.langue,
                    contrat=offre.contrat,
                ),
                lettre_tex=brouillons.lettre.tex if brouillons.lettre else "",
                cv_tex=brouillons.cv.tex if brouillons.cv else "",
                citations=sortie.citations,
                fiches=fiches,
                termes_interdits=termes_pas_d_experience(claude_md),
                justifications=sortie.justifications,
                compilations=compilations,
            )
        )
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier)
            ligne.statut = "pret_a_relire"
            ligne.pret_a_relire_le = self._horloge.maintenant().astimezone(UTC)
            ligne.langue = offre.langue
            ligne.variante_cv = brouillons.cv.chemin if brouillons.cv else None
            ligne.lettre = brouillons.lettre.chemin if brouillons.lettre else None
            ligne.rapport = rapport.model_dump(mode="json")
            ligne.justifications = sortie.justifications
            ligne.citations = [c.model_dump() for c in sortie.citations]
            ligne.version_prompt = self._prompt.version
            ligne.modele = self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION)
            for modification in sortie.modifications_de_contenu:
                session.add(_modification(dossier, modification, contenus, ligne.pret_a_relire_le))
            if self._push is not None:
                envoyer_a_tous(
                    session,
                    self._push,
                    Notification(
                        titre="Dossier prêt à relire",
                        corps=f"{offre.intitule} chez {offre.entreprise}",
                        url=f"/candidatures/{dossier}",
                    ),
                    maintenant=ligne.pret_a_relire_le,
                )
        with Session(self._engine) as session:
            lu = lire_dossier(session, dossier)
        assert lu is not None
        return lu

    def _offre(self, dossier: str) -> _Offre:
        with Session(self._engine) as session:
            ligne = session.get(DossierEnBase, dossier)
            if ligne is None or ligne.offre_id is None:
                raise CandidatureSansDossier(dossier)
            adequation = derniere_adequation(session, ligne.offre_id)
            if adequation is None or adequation.etape != "terminee":
                raise AdequationEnAttente(dossier)
            offre = session.get_one(OffreCanonique, ligne.offre_id)
            textes = session.scalars(
                select(Apparition.texte).where(
                    Apparition.offre_id == offre.id, Apparition.texte.is_not(None)
                )
            )
            texte = max((t for t in textes if t.strip()), key=len, default=None)
            langue = (
                (adequation.complete.langue if adequation.complete else None)
                or (detecter_langue(texte) if texte else None)
                or "fr"
            )
            return _Offre(
                id=offre.id,
                intitule=offre.titre,
                entreprise=offre.entreprise,
                ville=offre.ville,
                texte=texte,
                langue=langue,
                contrat=adequation.champs.contrat,
            )


def _message(dossier: str, offre: _Offre, jour: date) -> str:
    """Le contenu variable de la requête : la Candidature et son Offre, après le préfixe."""
    date_envoi = f"{jour.day} {_MOIS[offre.langue][jour.month - 1]} {jour.year}"
    lignes = [
        f"Candidature : {dossier}",
        f"Intitulé : {offre.intitule}",
        f"Entreprise : {offre.entreprise}",
        f"Lieu : {offre.ville or 'inconnu'}",
        f"Langue de l'Offre : {'anglais' if offre.langue == 'en' else 'français'}",
        f"Contrat : {offre.contrat or 'inconnu'}",
        f"Date d'envoi : {date_envoi}",
        "",
        "## Texte de l'Offre",
        "",
        offre.texte or "(Texte complet indisponible : seul le résumé ci-dessus est connu.)",
    ]
    return "\n".join(lignes)


def _fiches_projet(fiches: Sequence[FicheProjet]) -> str:
    return "\n\n".join(
        f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
        for fiche in fiches
    )


def _contenus_cv(contenus: Sequence[ContenuCv]) -> str:
    return "\n\n".join(
        f"### `{contenu.nom}`\n\n```latex\n{contenu.tex.strip()}\n```" for contenu in contenus
    )


def _exemples(lettres: Sequence[LettreValidee], entreprise: str) -> str:
    """Les lettres validées les plus récentes, sauf celles pour l'entreprise de l'Offre
    (leave-one-out : une Offre déjà rédigée ne sert pas d'exemple à elle-même)."""
    cible = normaliser_entreprise(entreprise)
    retenues = [
        lettre for lettre in lettres if normaliser_entreprise(_entreprise_de(lettre)) != cible
    ][:NOMBRE_D_EXEMPLES]
    if not retenues:
        return "(Aucune lettre validée.)"
    return "\n\n".join(
        f"### `{lettre.chemin}`\n\n```latex\n{lettre.tex.strip()}\n```" for lettre in retenues
    )


def _entreprise_de(lettre: LettreValidee) -> str:
    """L'entreprise d'une lettre : sa macro `\\entreprise`, sinon son nom de fichier."""
    macros = {m.nom: m.valeur for m in analyser_source(lettre.tex).macros}
    if "entreprise" in macros:
        return texte_brut(macros["entreprise"])
    return Path(lettre.chemin).stem.removeprefix("lettre_").replace("_", " ")


def _modification(
    dossier: str, proposee: ModificationProposee, contenus: Sequence[ContenuCv], moment
) -> ModificationDeContenu:
    contenu = next((c for c in contenus if c.nom == proposee.fichier.removesuffix(".tex")), None)
    fichier = f"cv/{proposee.fichier.removesuffix('.tex')}.tex"
    diff = None
    if contenu is not None and proposee.avant and proposee.avant in contenu.tex:
        nouveau = contenu.tex.replace(proposee.avant, proposee.apres, 1)
        diff = "".join(
            difflib.unified_diff(
                contenu.tex.splitlines(keepends=True),
                nouveau.splitlines(keepends=True),
                fromfile=f"a/{fichier}",
                tofile=f"b/{fichier}",
            )
        )
    return ModificationDeContenu(
        dossier=dossier,
        fichier=fichier,
        avant=proposee.avant,
        apres=proposee.apres,
        diff=diff,
        justification=proposee.justification,
        statut="proposee",
        proposee_le=moment,
    )
