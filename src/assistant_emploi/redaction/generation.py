"""Génération du Dossier de candidature, dans le worker dès « Je postule » (#58).

Usage :

    generateur = GenerateurDossier(engine=..., socle=..., depot=..., toolset=..., horloge=...)
    dossier = await generateur.generer("Lumen-Analytics_2026-12-04")

L'agent (étage `redaction`) écrit la Variante CV et la lettre en brouillon par les outils MCP
d'écriture du service Dépôt, liés à la Candidature (`redaction.outils`), sans commit, et peut
les compiler pour les corriger. Le code compile ensuite les brouillons, lance les vérifications
déterministes puis la Passe de vérification (#59), et enregistre le Dossier « prêt à relire »
avec leurs deux rapports, l'horodatage du SLO, le premier jet (`\\motivation`, `\\cvaccroche`,
`\\jobtitle` tels qu'écrits avant toute édition) et la trace Langfuse du run. Après une
édition directe, `reverifier` relance les deux vérifications sur les brouillons, sans rien
rédiger. Les modifications de fichiers de contenu que l'agent propose sont stockées à part avec
leur diff, jamais écrites dans le Dépôt. Après un retour libre de l'utilisateur, `regenerer` termine
le Tour de relecture (#61) : l'agent reprend la version relue avec le retour, et peut proposer un
interdit stylistique (`SortieRegeneration`).

Reprises : seule l'attente de l'Adéquation, avant tout appel au LLM, est reprise sans limite
par le worker (`AdequationEnAttente`). Une erreur transitoire du fournisseur pendant la
rédaction est reprise une fois (`RedactionAReprendre`) ; tout autre échec passe le Dossier en
« echec » avec sa cause, sans repayer la rédaction en boucle.
"""

import asyncio
import difflib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import AbstractToolset
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import derniere_adequation
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import (
    Brouillons,
    ContenuCv,
    ContexteRedaction,
    FicheProjet,
    LettreValidee,
)
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache
from assistant_emploi.notifications.libelles import corps_dossier_pret
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.service import envoyer_a_tous
from assistant_emploi.redaction.dossier import (
    DossierLu,
    PremierJet,
    clore_le_tour,
    empreinte_des_brouillons,
    lire_dossier,
    reecrire_variante_cv,
)
from assistant_emploi.redaction.latex import analyser_source, macros_de
from assistant_emploi.redaction.modeles import (
    Citation,
    EntreeVerification,
    OffreVisee,
    offre_balisee,
)
from assistant_emploi.redaction.models import (
    DecisionSurProposition,
    DossierEnBase,
    ModificationDeContenu,
    TourDeRelecture,
)
from assistant_emploi.redaction.outils import CandidatureEnRedaction
from assistant_emploi.redaction.passe import PasseDeVerification
from assistant_emploi.redaction.rapport import RapportPasse, RapportVerification
from assistant_emploi.redaction.relecture import variante_cv_de_base
from assistant_emploi.redaction.termes import termes_pas_d_experience
from assistant_emploi.redaction.verifications import verifier_redaction
from assistant_emploi.texte import NOMS_DE_LANGUE, detecter_langue

logger = logging.getLogger(__name__)

DOSSIER_PROMPTS = Path(__file__).parent / "prompts"
PROMPT_PAR_DEFAUT = DOSSIER_PROMPTS / "redaction_dossier.v3.md"

NOMBRE_D_EXEMPLES = 3
"""Les lettres validées les plus récentes données en exemples de style (#8 : 2 ou 3)."""

REPRISES_DU_FOURNISSEUR = 1
"""Les reprises permises après une erreur transitoire du fournisseur pendant la rédaction."""

ERREURS_TRANSITOIRES = (ModelAPIError, httpx.TransportError)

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
    encore. Rien n'a été payé : le travail est repris plus tard."""


class RedactionAReprendre(RuntimeError):
    """Une erreur transitoire du fournisseur a interrompu la rédaction : une reprise reste."""


class PasseAReprendre(RuntimeError):
    """Une erreur transitoire du fournisseur a interrompu la Passe de vérification d'un
    Dossier édité : le worker la reprend, seule."""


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


class SortieRegeneration(SortieRedaction):
    """Ce que l'agent rend après un Tour de relecture (#61) : un champ de plus, l'ajout aux
    interdits stylistiques qu'il propose. Un type à part : la sortie de la génération, donc la
    clé de ses cassettes, ne change pas."""

    interdit_stylistique: str = Field(
        default="",
        description="Si le retour est une remarque de style qui vaut pour toutes les lettres : "
        "l'interdit à ajouter aux interdits stylistiques du `CLAUDE.md`, en une ligne courte. "
        "Vide sinon.",
    )


@dataclass(frozen=True)
class _Tour:
    """Le retour libre de l'utilisateur et la version qu'il a relue, que la régénération reprend."""

    retour: str
    avant: Brouillons
    precedents: list[str]
    """Les retours des tours précédents, dans l'ordre : déjà pris en compte, à ne pas défaire."""


@dataclass(frozen=True)
class _Redaction:
    """Ce que l'agent a produit : sa sortie, ses brouillons et la trace de son run."""

    sortie: SortieRedaction
    brouillons: Brouillons
    trace: str | None


class GenerateurDossier:
    """Génère le Dossier de candidature d'une Candidature « en préparation ».

    Aucune transaction n'est ouverte pendant un appel au LLM ou au service Dépôt. Le `toolset`
    (outils de rédaction liés à la Candidature) est injecté par l'appelant : le worker, qui
    l'assemble depuis les réglages.
    """

    def __init__(
        self,
        *,
        engine: Engine,
        socle: SocleLLM,
        depot: Depot,
        toolset: AbstractToolset[CandidatureEnRedaction],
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
        self._passe = PasseDeVerification(socle)

    async def generer(self, dossier: str) -> DossierLu:
        """Rédige, compile et vérifie le Dossier, puis l'enregistre « prêt à relire ». Un
        Dossier déjà prêt à relire est rendu tel quel.

        Lève `CandidatureSansDossier` sans « Je postule » enregistré, `AdequationEnAttente`
        tant que l'Adéquation de l'Offre n'est pas terminée, `RedactionAReprendre` après une
        erreur transitoire du fournisseur s'il reste une reprise ; sinon, un échec est
        enregistré (statut « echec ») et le Dossier est rendu.
        """
        deja = await asyncio.to_thread(self._lire, dossier)
        if deja.statut == "pret_a_relire":
            return deja
        offre_id, offre = await asyncio.to_thread(self._offre, dossier)
        version = deja.version_fiches
        try:
            contexte, redaction, rapport = await self._rediger_et_verifier(dossier, offre_id, offre)
        except ERREURS_TRANSITOIRES as erreur:
            if deja.reprises < REPRISES_DU_FOURNISSEUR:
                await asyncio.to_thread(self._compter_une_reprise, dossier)
                raise RedactionAReprendre(dossier) from erreur
            return await asyncio.to_thread(self._echouer, dossier, erreur)
        except Exception as erreur:
            logger.exception("Dossier %s : génération en échec", dossier)
            return await asyncio.to_thread(self._echouer, dossier, erreur)
        passe = await self._passer(dossier, offre, contexte, redaction.brouillons)
        lu = await asyncio.to_thread(
            self._enregistrer, dossier, offre, contexte, redaction, rapport, passe, version
        )
        await asyncio.to_thread(self._notifier, lu, offre, "Dossier prêt à relire")
        return lu

    async def reverifier(self, dossier: str, *, forcer_la_passe: bool = False) -> DossierLu:
        """Relance les vérifications déterministes et la Passe de vérification sur les
        brouillons tels qu'ils sont, après une édition directe, sans rien rédiger : les
        rapports sont remplacés, le premier jet et les citations de la rédaction restent.

        La Passe (un appel LLM) ne tourne pas si elle a réussi sur ces mêmes brouillons
        (`DossierLu.passe_a_jour`, sans échec depuis) : son rapport est gardé. Seuls les
        brouillons en décident : un changement des Fiches projet ou du CLAUDE.md ne la relance pas.
        `forcer_la_passe` (ou `DossierLu.passe_forcee`, due à un Fait nouveau confirmé, #115)
        la relance quand même : les Fiches projet ont changé sous des brouillons inchangés.

        Ne fait rien, et rend le Dossier tel quel, hors d'un Dossier « prêt à relire » dont
        la Candidature est « en préparation » : avant, la génération vérifiera elle-même ;
        après, le texte n'est plus censé changer.

        Un échec de la passe garde l'ancien rapport, périmé (`DossierLu.passe_a_jour`), et
        note sa cause dans `erreur_passe` ; s'il est transitoire, `PasseAReprendre` est levée
        pour que le worker la reprenne.
        """
        lu = await asyncio.to_thread(self._lire, dossier)
        if lu.statut != "pret_a_relire":
            return lu
        version = lu.version_fiches  # lue avant les Fiches : voir `version_fiches_passe`
        suivi = await asyncio.to_thread(self._depot.suivi, dossier)
        if suivi.etat != "en_preparation":
            return lu
        _, offre = await asyncio.to_thread(self._offre, dossier)
        contexte = await asyncio.to_thread(self._depot.contexte_redaction, dossier)
        brouillons = await asyncio.to_thread(self._depot.brouillons, dossier)
        rapport = await self._verifier(
            dossier,
            offre,
            contexte,
            brouillons,
            lu.citations,
            lu.justifications,
            lu.decisions_surcharges,
        )
        forcee = forcer_la_passe or lu.passe_forcee
        if (
            not forcee
            and lu.passe is not None
            and lu.erreur_passe is None
            and lu.passe_a_jour(brouillons)
        ):
            passe = lu.passe
        else:
            passe = await self._passer(dossier, offre, contexte, brouillons)
        lu = await asyncio.to_thread(
            self._enregistrer_les_rapports, dossier, brouillons, rapport, passe, version
        )
        if isinstance(passe, ERREURS_TRANSITOIRES):
            raise PasseAReprendre(dossier) from passe
        return lu

    async def regenerer(self, dossier: str, *, reprise_permise: bool = True) -> DossierLu:
        """Termine le Tour de relecture en cours : l'agent réécrit la Variante CV et la lettre
        avec le retour libre de l'utilisateur, puis les vérifications et la Passe de vérification
        suivent, comme à la génération. Le tour est enregistré avec la version relue, figée à
        la demande (sans son PDF), et le premier jet devient la nouvelle version de l'agent.

        Rien n'est fait sans retour en cours. Un retour plus récent arrivé pendant le travail
        le rend périmé : il n'enregistre rien et remet la version relue, que la régénération
        suivante reprend. Une erreur transitoire du fournisseur est reprise comme à la
        génération (`RedactionAReprendre`, une fois par retour), si `reprise_permise` : le
        worker l'interdit à sa dernière tentative. Tout autre échec, où qu'il survienne,
        remet la version relue et clôt le tour avec sa cause (`erreur_tour`) en gardant le
        retour (`retour_en_echec`) : le Dossier n'est jamais laissé en régénération. Si la
        version relue n'a pas pu être remise, elle reste figée et la cause le dit : le tour
        suivant repartira d'elle. Hors de la Relecture (Candidature plus en préparation), le
        tour est clos sans rien enregistrer ni réécrire.
        """
        lu = await asyncio.to_thread(self._lire, dossier)
        if lu.retour_en_cours is None:
            return lu
        try:
            return await self._regenerer(dossier, lu, reprise_permise)
        except RedactionAReprendre:
            raise
        except Exception as erreur:
            # Le filet : une panne hors des cas prévus (la base…) ne laisse pas le tour en cours.
            logger.exception("Dossier %s : régénération interrompue", dossier)
            await asyncio.to_thread(self._clore_le_tour, dossier, lu.demande, cause(erreur))
            raise

    async def _regenerer(self, dossier: str, lu: DossierLu, reprise_permise: bool) -> DossierLu:
        demande = lu.demande
        try:
            avant = lu.version_relue or await asyncio.to_thread(self._depot.brouillons, dossier)
        except Exception as erreur:
            logger.exception("Dossier %s : version relue illisible", dossier)
            return await asyncio.to_thread(self._clore_le_tour, dossier, demande, cause(erreur))
        assert lu.retour_en_cours is not None
        tour = _Tour(lu.retour_en_cours, avant, [t.retour for t in lu.tours])
        try:
            if fin := await self._hors_relecture(dossier, lu):
                return await asyncio.to_thread(self._clore_le_tour, dossier, demande, fin)
            offre_id, offre = await asyncio.to_thread(self._offre, dossier)
            contexte, redaction, rapport = await self._rediger_et_verifier(
                dossier, offre_id, offre, tour
            )
            if redaction.brouillons.cv is None or redaction.brouillons.lettre is None:
                raise ValueError("un brouillon manque après la régénération")
            passe = await self._passer(dossier, offre, contexte, redaction.brouillons)
        except ERREURS_TRANSITOIRES as erreur:
            remise = await asyncio.to_thread(self._restaurer, dossier, avant, lu.langue)
            if reprise_permise and await asyncio.to_thread(
                self._compter_une_reprise_du_tour, dossier, demande
            ):
                raise RedactionAReprendre(dossier) from erreur
            return await asyncio.to_thread(
                self._clore_le_tour, dossier, demande, cause(erreur), remise
            )
        except Exception as erreur:
            logger.exception("Dossier %s : régénération en échec", dossier)
            remise = await asyncio.to_thread(self._restaurer, dossier, avant, lu.langue)
            return await asyncio.to_thread(
                self._clore_le_tour, dossier, demande, cause(erreur), remise
            )
        resultat = await asyncio.to_thread(
            self._enregistrer_le_tour,
            dossier,
            demande,
            tour,
            contexte,
            redaction,
            rapport,
            passe,
            lu.version_fiches,
        )
        if resultat is None:
            await asyncio.to_thread(self._restaurer, dossier, avant, lu.langue)
            return await asyncio.to_thread(self._lire, dossier)
        enregistre, compte = resultat
        if compte:
            await asyncio.to_thread(self._notifier, enregistre, offre, "Dossier régénéré")
        return enregistre

    async def _hors_relecture(self, dossier: str, lu: DossierLu) -> str | None:
        """Pourquoi le Tour de relecture ne peut plus aboutir, ou `None` : le Dossier n'est
        plus prêt à relire, ou la Candidature n'est plus en préparation (abandonnée, prête)."""
        if lu.statut != "pret_a_relire":
            return f"le Dossier n'est pas prêt à relire ({lu.statut})"
        etat = (await asyncio.to_thread(self._depot.suivi, dossier)).etat
        if etat != "en_preparation":
            return f"la Candidature n'est plus en préparation ({etat})"
        return None

    # --- les étapes ----------------------------------------------------------------------

    async def _rediger_et_verifier(
        self, dossier: str, offre_id: int, offre: OffreVisee, tour: _Tour | None = None
    ) -> tuple[ContexteRedaction, _Redaction, RapportVerification]:
        """Le contexte lu au Dépôt, le run de l'agent, puis les vérifications déterministes :
        une nouvelle version n'a encore aucune décision de l'utilisateur sur ses surcharges."""
        contexte = await asyncio.to_thread(self._depot.contexte_redaction, dossier)
        redaction = await self._rediger(dossier, offre_id, offre, contexte, tour)
        rapport = await self._verifier(
            dossier,
            offre,
            contexte,
            redaction.brouillons,
            redaction.sortie.citations,
            redaction.sortie.justifications,
            {},
        )
        return contexte, redaction, rapport

    async def _rediger(
        self,
        dossier: str,
        offre_id: int,
        offre: OffreVisee,
        contexte: ContexteRedaction,
        tour: _Tour | None = None,
    ) -> _Redaction:
        """Le run de l'agent : il écrit et compile les brouillons par ses outils. Pendant un
        Tour de relecture, il reprend la version relue avec le retour de l'utilisateur."""
        sortie, trace = await lancer_l_agent(
            self._socle,
            self._prompt,
            self._toolset,
            dossier=dossier,
            offre=offre,
            contexte=contexte,
            jour=self._horloge.aujourd_hui(),
            offre_id=offre_id,
            tour=tour,
        )
        brouillons = await asyncio.to_thread(self._depot.brouillons, dossier)
        return _Redaction(sortie, brouillons, trace)

    async def _verifier(
        self,
        dossier: str,
        offre: OffreVisee,
        contexte: ContexteRedaction,
        brouillons: Brouillons,
        citations: list[Citation],
        justifications: dict[str, str],
        decisions_surcharges: dict[str, DecisionSurProposition],
    ) -> RapportVerification:
        """Les vérifications déterministes, après compilation des brouillons."""
        compilations = await asyncio.to_thread(self._depot.compiler_brouillons, dossier)
        return verifier_redaction(
            EntreeVerification(
                offre=offre,
                lettre_tex=brouillons.lettre.tex if brouillons.lettre else "",
                cv_tex=brouillons.cv.tex if brouillons.cv else "",
                citations=citations,
                fiches=contexte.fiches_projet,
                termes_interdits=termes_pas_d_experience(contexte.claude_md),
                justifications=justifications,
                decisions_surcharges=decisions_surcharges,
                compilations=compilations,
                template_lettre=contexte.template_lettre,
            )
        )

    async def _passer(
        self, dossier: str, offre: OffreVisee, contexte: ContexteRedaction, brouillons: Brouillons
    ) -> RapportPasse | BaseException:
        """La Passe de vérification, dont l'échec est rendu au lieu d'être levé : il ne fait
        ni reprendre ni échouer la rédaction, déjà faite et payée."""
        try:
            return await self._passe.verifier(
                lettre_tex=brouillons.lettre.tex if brouillons.lettre else "",
                cv_tex=brouillons.cv.tex if brouillons.cv else "",
                fiches=contexte.fiches_projet,
                claude_md=contexte.claude_md,
                offre=offre.texte or "",
            )
        except Exception as erreur:
            logger.exception("Dossier %s : Passe de vérification en échec", dossier)
            return erreur

    def _enregistrer(
        self,
        dossier: str,
        offre: OffreVisee,
        contexte: ContexteRedaction,
        redaction: _Redaction,
        rapport: RapportVerification,
        passe: RapportPasse | BaseException,
        version_fiches: int,
    ) -> DossierLu:
        maintenant = self._horloge.maintenant().astimezone(UTC)
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier)
            ligne.statut = "pret_a_relire"
            ligne.pret_a_relire_le = maintenant
            ligne.erreur = None
            ligne.langue = offre.langue
            base = variante_cv_de_base(redaction.brouillons.cv, contexte.variantes_cv)
            ligne.variante_cv_de_base = base.chemin if base else None
            self._noter_la_redaction(
                session, ligne, contexte, redaction, rapport, passe, version_fiches
            )
        return self._lire(dossier)

    def _noter_la_redaction(
        self,
        session: Session,
        ligne: DossierEnBase,
        contexte: ContexteRedaction,
        redaction: _Redaction,
        rapport: RapportVerification,
        passe: RapportPasse | BaseException,
        version_fiches: int,
    ) -> None:
        """Ce que la génération et le Tour de relecture enregistrent de la même façon : les
        brouillons, le premier jet, la trace, les rapports, la sortie de l'agent (les décisions
        sur les surcharges de l'ancienne version sont remises à zéro) et les modifications de
        contenu qu'il propose."""
        maintenant = self._horloge.maintenant().astimezone(UTC)
        brouillons = redaction.brouillons
        ligne.variante_cv = brouillons.cv.chemin if brouillons.cv else None
        ligne.lettre = brouillons.lettre.chemin if brouillons.lettre else None
        ligne.premier_jet = premier_jet(brouillons).model_dump()
        ligne.trace = redaction.trace
        ligne.rapport = rapport.model_dump(mode="json")
        _noter_la_passe(ligne, brouillons, passe, version_fiches)
        ligne.justifications = redaction.sortie.justifications
        ligne.decisions_surcharges = None
        ligne.valeurs_surcharges_refusees = None
        session.execute(
            delete(ModificationDeContenu).where(
                ModificationDeContenu.dossier == ligne.dossier,
                ModificationDeContenu.statut == "annulee",
            )
        )
        ligne.citations = [c.model_dump() for c in redaction.sortie.citations]
        ligne.version_prompt = self._prompt.version
        ligne.modele = self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION)
        for proposee in redaction.sortie.modifications_de_contenu:
            session.add(_modification(ligne.dossier, proposee, contexte.contenus_cv, maintenant))

    def _enregistrer_le_tour(
        self,
        dossier: str,
        demande: int,
        tour: _Tour,
        contexte: ContexteRedaction,
        redaction: _Redaction,
        rapport: RapportVerification,
        passe: RapportPasse | BaseException,
        version_fiches: int,
    ) -> tuple[DossierLu, bool] | None:
        """Enregistre le Tour de relecture et la nouvelle version, si la demande est toujours
        la dernière ; sinon rien, et `None`. Le booléen dit si un tour a été compté : une
        Candidature sortie de la Relecture clôt le tour sans rien enregistrer. Les propositions
        de l'ancienne version qui attendaient une décision (surcharges, modifications de
        contenu) sont retirées : la régénération repropose ce qui vaut toujours."""
        sortie = redaction.sortie
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier, with_for_update=True)
            if ligne.demande != demande or ligne.retour_en_cours is None:
                return None
            # L'état de la Candidature est relu sous le verrou de la ligne, au dernier moment :
            # un abandon pendant la passe ne compte pas de tour. Seule exception à la règle
            # « pas d'appel au Dépôt dans une transaction », pour une lecture brève.
            etat = self._depot.suivi(dossier).etat
            if etat != "en_preparation":
                clore_le_tour(ligne, f"la Candidature n'est plus en préparation ({etat})")
                session.flush()
                return self._lire_dans(session, dossier), False
            relue = premier_jet(tour.avant)
            numero = 1 + session.scalar(
                select(func.count()).where(TourDeRelecture.dossier == dossier)
            )
            interdit = (
                sortie.interdit_stylistique.strip()
                if isinstance(sortie, SortieRegeneration)
                else ""
            )
            session.add(
                TourDeRelecture(
                    dossier=dossier,
                    numero=numero,
                    retour=tour.retour,
                    motivation=relue.motivation,
                    cvaccroche=relue.cvaccroche,
                    jobtitle=relue.jobtitle,
                    trace=ligne.trace,
                    fait_le=self._horloge.maintenant().astimezone(UTC),
                    interdit_propose=interdit or None,
                )
            )
            session.execute(
                delete(ModificationDeContenu).where(
                    ModificationDeContenu.dossier == dossier,
                    ModificationDeContenu.statut == "proposee",
                )
            )
            ligne.retour_en_cours = None
            ligne.version_relue = None
            ligne.erreur_tour = None
            ligne.retour_en_echec = None
            self._noter_la_redaction(
                session, ligne, contexte, redaction, rapport, passe, version_fiches
            )
        return self._lire(dossier), True

    def _clore_le_tour(
        self, dossier: str, demande: int, pourquoi: str, remise: bool = True
    ) -> DossierLu:
        """Clôt le Tour de relecture sans nouvelle version, si la demande est toujours la
        dernière : le Dossier est libéré, la cause notée et le retour gardé. Si la version
        relue n'a pas été remise (`remise` faux), elle reste figée pour le tour suivant."""
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier, with_for_update=True)
            if ligne.demande == demande and ligne.retour_en_cours is not None:
                clore_le_tour(ligne, pourquoi, version_relue_remise=remise)
        return self._lire(dossier)

    def _compter_une_reprise_du_tour(self, dossier: str, demande: int) -> bool:
        """Vrai si le retour en cours a encore une reprise après une erreur transitoire du
        fournisseur (le compteur `reprises` repart de zéro à chaque retour), et la compte."""
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier, with_for_update=True)
            if ligne.demande != demande or ligne.reprises >= REPRISES_DU_FOURNISSEUR:
                return False
            ligne.reprises += 1
            return True

    def _restaurer(self, dossier: str, avant: Brouillons, langue: str | None) -> bool:
        """Remet la version relue, macro pour macro, et la recompile : l'agent a pu réécrire
        les brouillons avant l'échec ou la péremption de sa régénération. Faux si le Dépôt
        ne l'a pas permis (injoignable, Candidature sortie de la Relecture)."""
        try:
            if avant.cv is not None:
                reecrire_variante_cv(self._depot, dossier, avant.cv, langue)
            if avant.lettre is not None:
                self._depot.ecrire_lettre(dossier, macros=macros_de(avant.lettre.tex))
            self._depot.compiler_brouillons(dossier)
        except Exception:
            logger.exception("Dossier %s : version relue non remise", dossier)
            return False
        return True

    def _enregistrer_les_rapports(
        self,
        dossier: str,
        brouillons: Brouillons,
        rapport: RapportVerification,
        passe: RapportPasse | BaseException,
        version_fiches: int,
    ) -> DossierLu:
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier)
            ligne.rapport = rapport.model_dump(mode="json")
            _noter_la_passe(ligne, brouillons, passe, version_fiches)
        return self._lire(dossier)

    def _notifier(self, lu: DossierLu, offre: OffreVisee, titre: str) -> None:
        """L'annonce par Web Push, isolée : sa panne (la base…) ne défait ni n'interrompt ce
        qui est déjà enregistré."""
        if self._push is None:
            return
        try:
            self._envoyer(lu, offre, titre)
        except Exception:
            logger.exception("Dossier %s : notification « %s » non envoyée", lu.dossier, titre)

    def _envoyer(self, lu: DossierLu, offre: OffreVisee, titre: str) -> None:
        assert self._push is not None
        with Session(self._engine) as session, session.begin():
            envoyer_a_tous(
                session,
                self._push,
                Notification(
                    titre=titre,
                    corps=corps_dossier_pret(offre.intitule, offre.entreprise),
                    url=f"/candidatures?{urlencode({'dossier': lu.dossier, 'vue': 'relecture'})}",
                ),
                maintenant=self._horloge.maintenant().astimezone(UTC),
            )

    # --- la base ---------------------------------------------------------------------------

    def _lire(self, dossier: str) -> DossierLu:
        with Session(self._engine) as session:
            return self._lire_dans(session, dossier)

    @staticmethod
    def _lire_dans(session: Session, dossier: str) -> DossierLu:
        lu = lire_dossier(session, dossier)
        if lu is None or lu.offre_id is None:
            raise CandidatureSansDossier(dossier)
        return lu

    def _offre(self, dossier: str) -> tuple[int, OffreVisee]:
        with Session(self._engine) as session:
            offre_id = session.get_one(DossierEnBase, dossier).offre_id
            assert offre_id is not None
            adequation = derniere_adequation(session, offre_id)
            if adequation is None or adequation.etape != "terminee":
                raise AdequationEnAttente(dossier)
            offre = session.get_one(OffreCanonique, offre_id)
            texte = offre.texte_retenu  # un texte complet, à défaut un extrait d'alerte
            langue = (
                (adequation.complete.langue if adequation.complete else None)
                or (detecter_langue(texte) if texte else None)
                or "fr"
            )
            return offre_id, OffreVisee(
                entreprise=offre.entreprise,
                intitule=offre.titre,
                ville=offre.ville,
                langue=langue,
                texte=texte,
                contrat=adequation.champs.avec_connus(offre.champs).contrat,
            )

    def _compter_une_reprise(self, dossier: str) -> None:
        with Session(self._engine) as session, session.begin():
            session.get_one(DossierEnBase, dossier).reprises += 1

    def _echouer(self, dossier: str, erreur: BaseException) -> DossierLu:
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier)
            ligne.statut = "echec"
            ligne.erreur = cause(erreur)
        return self._lire(dossier)


async def lancer_l_agent(
    socle: SocleLLM,
    prompt: Prompt,
    toolset: AbstractToolset[CandidatureEnRedaction],
    *,
    dossier: str,
    offre: OffreVisee,
    contexte: ContexteRedaction,
    jour: date,
    offre_id: int | None = None,
    tour: _Tour | None = None,
) -> tuple[SortieRedaction, str | None]:
    """Un run de l'agent de rédaction, le même en production et dans une Comparaison à l'aveugle
    (#71) : il écrit ses brouillons par le `toolset` ; rend sa sortie et sa trace Langfuse."""
    assert offre.langue is not None
    agent = socle.agent(
        prompt,
        etage=Etage.REDACTION,
        output_type=SortieRegeneration if tour else SortieRedaction,
        variables=_variables(contexte, offre, tour),
        model_settings=REGLAGES,
        offre_id=offre_id,
        toolsets=[toolset],
        deps_type=CandidatureEnRedaction,
    )
    with span_de_tache(prompt.nom) as span:
        resultat = await agent.run(
            _message(offre, jour, tour),
            deps=CandidatureEnRedaction(dossier=dossier, langue=offre.langue),
        )
    return resultat.output, identifiant_de_trace(span)


def _noter_la_passe(
    ligne: DossierEnBase,
    brouillons: Brouillons,
    passe: RapportPasse | BaseException,
    version_fiches: int,
) -> None:
    """Un rapport remplace le précédent, avec l'empreinte des brouillons vérifiés et la
    `version_fiches` lue avant ses Fiches (un Fait nouveau confirmé pendant la passe la
    laisse forcée) ; un échec garde le précédent, et son empreinte qui le dit périmé, et note
    sa cause."""
    if isinstance(passe, BaseException):
        ligne.erreur_passe = cause(passe)
    else:
        ligne.passe = passe.model_dump(mode="json")
        ligne.empreinte_passe = empreinte_des_brouillons(brouillons)
        ligne.erreur_passe = None
        ligne.version_fiches_passe = max(ligne.version_fiches_passe, version_fiches)


def cause(erreur: BaseException) -> str:
    """La cause d'un échec, telle qu'elle est notée en base (`erreur`, `erreur_passe`)."""
    return f"{type(erreur).__name__} : {erreur}"[:2000]


def fiches_en_texte(fiches: Sequence[FicheProjet]) -> str:
    """Les Fiches projet telles que les prompts de rédaction les donnent à l'agent."""
    return "\n\n".join(
        f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
        for fiche in fiches
    )


def premier_jet(brouillons: Brouillons) -> PremierJet:
    """`\\motivation`, `\\cvaccroche` et `\\jobtitle` tels que l'agent les a écrits en dernier
    avant « prêt à relire » : la référence de la distance d'édition (#14)."""
    macros = {
        m.nom: m.valeur
        for brouillon in (brouillons.lettre, brouillons.cv)
        if brouillon is not None
        for m in analyser_source(brouillon.tex).macros
    }
    return PremierJet(
        motivation=macros.get("motivation"),
        cvaccroche=macros.get("cvaccroche"),
        jobtitle=macros.get("jobtitle"),
    )


def _variables(
    contexte: ContexteRedaction, offre: OffreVisee, tour: _Tour | None = None
) -> dict[str, str]:
    contenus = [c for c in contexte.contenus_cv if c.langue == offre.langue]
    return {
        "claude_md": contexte.claude_md.strip(),
        "fiches_projet": fiches_en_texte(contexte.fiches_projet),
        "contenus_cv": "\n\n".join(
            f"### `{contenu.nom}`\n\n```latex\n{contenu.tex.strip()}\n```" for contenu in contenus
        ),
        "exemples": _exemples(contexte),
        "consigne_de_langue_du_template": _consigne_de_langue_du_template(contexte, offre),
        "tour_de_relecture": CONSIGNE_DU_TOUR if tour else "",
    }


CONSIGNE_DU_TOUR = "\n\n" + (DOSSIER_PROMPTS / "redaction_dossier_tour.v2.md").read_text(
    encoding="utf-8"
).rstrip("\n")
"""Le bloc ajouté au prompt `redaction_dossier` pendant un Tour de relecture, et seulement
alors : sans retour, le prompt est identique (les cassettes de la génération restent
valides). Un fragment sans variable, versionné à côté du prompt qu'il complète."""


def _consigne_de_langue_du_template(contexte: ContexteRedaction, offre: OffreVisee) -> str:
    """Vide quand le template est dans la langue de l'Offre, pour ne rien changer au prompt."""
    template = contexte.template_lettre
    if template is None or offre.langue is None or template.langue == offre.langue:
        return ""
    return (
        f" Le template de lettre `{template.nom}` est en {NOMS_DE_LANGUE[template.langue]} : "
        "ses valeurs par défaut le sont aussi. Surcharge d'office `accroche`, `valeur` et "
        f"`conclusion` pour les réécrire en {NOMS_DE_LANGUE[offre.langue]}."
    )


def exemples_de_style(contexte: ContexteRedaction) -> list[LettreValidee]:
    """Les lettres validées les plus récentes, sans celle de l'Offre (leave-one-out).

    Une lettre est exclue quand elle porte encore l'en-tête de brouillon de cette Candidature
    (le seul lien exact entre une lettre et son Offre), ou quand elle est pour la même
    entreprise : une approximation, faute de lien entre les lettres commitées et les dossiers
    de `Candidatures/`, qui écarte aussi une autre Offre chez la même entreprise. Les lettres
    d'exemple du template ne sont pas des lettres validées : le Dépôt les écarte déjà.
    """
    return [
        lettre
        for lettre in contexte.lettres_validees
        if lettre.candidature != contexte.candidature and lettre.entreprise != contexte.entreprise
    ][:NOMBRE_D_EXEMPLES]


def _exemples(contexte: ContexteRedaction) -> str:
    retenues = exemples_de_style(contexte)
    if not retenues:
        return "(Aucune lettre validée.)"
    return "\n\n".join(
        f"### `{lettre.chemin}`\n\n```latex\n{lettre.tex.strip()}\n```" for lettre in retenues
    )


def _message(offre: OffreVisee, jour: date, tour: _Tour | None = None) -> str:
    """Le contenu variable de la requête : l'Offre, après le préfixe ; pendant un Tour de
    relecture, la version relue et le retour de l'utilisateur à la suite."""
    assert offre.langue is not None
    date_envoi = f"{jour.day} {_MOIS[offre.langue][jour.month - 1]} {jour.year}"
    lignes = [
        f"Langue de l'Offre : {NOMS_DE_LANGUE[offre.langue]}",
        f"Contrat : {offre.contrat or 'inconnu'}",
        f"Date d'envoi : {date_envoi}",
        "",
        offre_balisee(offre, "(Texte complet indisponible : seul le résumé ci-dessus est connu.)"),
    ]
    if tour is not None:
        lignes += [
            "",
            "## Version relue",
            "",
            *(
                f"### `{brouillon.chemin}`\n\n```latex\n{brouillon.tex.strip()}\n```\n"
                for brouillon in (tour.avant.cv, tour.avant.lettre)
                if brouillon is not None
            ),
        ]
        if tour.precedents:
            lignes += [
                "## Retours des tours précédents",
                "",
                "Ils sont déjà pris en compte dans la version relue : ne défais pas ces "
                "demandes. La demande en cours est le retour qui suit.",
                "",
                *(f"{i}. {retour}" for i, retour in enumerate(tour.precedents, start=1)),
                "",
            ]
        lignes += [
            "## Retour du candidat",
            "",
            tour.retour,
        ]
    return "\n".join(lignes)


def _modification(
    dossier: str, proposee: ModificationProposee, contenus: Sequence[ContenuCv], moment: datetime
) -> ModificationDeContenu:
    nom = proposee.fichier.removesuffix(".tex")
    contenu = next((c for c in contenus if c.nom == nom), None)
    diff = None
    if contenu is not None and proposee.avant and proposee.avant in contenu.tex:
        nouveau = contenu.tex.replace(proposee.avant, proposee.apres, 1)
        diff = "".join(
            difflib.unified_diff(
                contenu.tex.splitlines(keepends=True),
                nouveau.splitlines(keepends=True),
                fromfile=f"a/{contenu.chemin}",
                tofile=f"b/{contenu.chemin}",
            )
        )
    return ModificationDeContenu(
        dossier=dossier,
        fichier=contenu.chemin if contenu else proposee.fichier,
        avant=proposee.avant,
        apres=proposee.apres,
        diff=diff,
        justification=proposee.justification,
        statut="proposee",
        proposee_le=moment,
    )
