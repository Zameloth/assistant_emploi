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
leur diff, jamais écrites dans le Dépôt.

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
from sqlalchemy import Engine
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
    empreinte_des_brouillons,
    lire_dossier,
)
from assistant_emploi.redaction.latex import analyser_source
from assistant_emploi.redaction.modeles import Citation, EntreeVerification, OffreVisee
from assistant_emploi.redaction.models import (
    DecisionSurProposition,
    DossierEnBase,
    ModificationDeContenu,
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
PROMPT_PAR_DEFAUT = DOSSIER_PROMPTS / "redaction_dossier.v2.md"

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
        try:
            contexte = await asyncio.to_thread(self._depot.contexte_redaction, dossier)
            redaction = await self._rediger(dossier, offre_id, offre, contexte)
            rapport = await self._verifier(
                dossier,
                offre,
                contexte,
                redaction.brouillons,
                redaction.sortie.citations,
                redaction.sortie.justifications,
                {},
            )
        except ERREURS_TRANSITOIRES as erreur:
            if deja.reprises < REPRISES_DU_FOURNISSEUR:
                await asyncio.to_thread(self._compter_une_reprise, dossier)
                raise RedactionAReprendre(dossier) from erreur
            return await asyncio.to_thread(self._echouer, dossier, erreur)
        except Exception as erreur:
            logger.exception("Dossier %s : génération en échec", dossier)
            return await asyncio.to_thread(self._echouer, dossier, erreur)
        passe = await self._passer(dossier, contexte, redaction.brouillons)
        lu = await asyncio.to_thread(
            self._enregistrer, dossier, offre, contexte, redaction, rapport, passe
        )
        await asyncio.to_thread(self._notifier, lu, offre)
        return lu

    async def reverifier(self, dossier: str) -> DossierLu:
        """Relance les vérifications déterministes et la Passe de vérification sur les
        brouillons tels qu'ils sont, après une édition directe, sans rien rédiger : les
        rapports sont remplacés, le premier jet et les citations de la rédaction restent.

        La Passe (un appel LLM) ne tourne pas si elle a réussi sur ces mêmes brouillons
        (`DossierLu.passe_a_jour`, sans échec depuis) : son rapport est gardé. Seuls les
        brouillons en décident : un changement des Fiches projet ou du CLAUDE.md ne la relance pas.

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
        if lu.passe is not None and lu.erreur_passe is None and lu.passe_a_jour(brouillons):
            passe = lu.passe
        else:
            passe = await self._passer(dossier, contexte, brouillons)
        lu = await asyncio.to_thread(
            self._enregistrer_les_rapports, dossier, brouillons, rapport, passe
        )
        if isinstance(passe, ERREURS_TRANSITOIRES):
            raise PasseAReprendre(dossier) from passe
        return lu

    # --- les étapes ----------------------------------------------------------------------

    async def _rediger(
        self, dossier: str, offre_id: int, offre: OffreVisee, contexte: ContexteRedaction
    ) -> _Redaction:
        """Le run de l'agent : il écrit et compile les brouillons par ses outils."""
        assert offre.langue is not None
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.REDACTION,
            output_type=SortieRedaction,
            variables=_variables(contexte, offre),
            model_settings=REGLAGES,
            offre_id=offre_id,
            toolsets=[self._toolset],
            deps_type=CandidatureEnRedaction,
        )
        with span_de_tache(self._prompt.nom) as span:
            resultat = await agent.run(
                _message(offre, self._horloge.aujourd_hui()),
                deps=CandidatureEnRedaction(dossier=dossier, langue=offre.langue),
            )
        brouillons = await asyncio.to_thread(self._depot.brouillons, dossier)
        return _Redaction(resultat.output, brouillons, identifiant_de_trace(span))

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
        self, dossier: str, contexte: ContexteRedaction, brouillons: Brouillons
    ) -> RapportPasse | BaseException:
        """La Passe de vérification, dont l'échec est rendu au lieu d'être levé : il ne fait
        ni reprendre ni échouer la rédaction, déjà faite et payée."""
        try:
            return await self._passe.verifier(
                lettre_tex=brouillons.lettre.tex if brouillons.lettre else "",
                cv_tex=brouillons.cv.tex if brouillons.cv else "",
                fiches=contexte.fiches_projet,
                claude_md=contexte.claude_md,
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
    ) -> DossierLu:
        maintenant = self._horloge.maintenant().astimezone(UTC)
        brouillons = redaction.brouillons
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier)
            ligne.statut = "pret_a_relire"
            ligne.pret_a_relire_le = maintenant
            ligne.erreur = None
            ligne.langue = offre.langue
            ligne.variante_cv = brouillons.cv.chemin if brouillons.cv else None
            ligne.lettre = brouillons.lettre.chemin if brouillons.lettre else None
            ligne.premier_jet = premier_jet(brouillons).model_dump()
            base = variante_cv_de_base(brouillons.cv, contexte.variantes_cv)
            ligne.variante_cv_de_base = base.chemin if base else None
            ligne.trace = redaction.trace
            ligne.rapport = rapport.model_dump(mode="json")
            _noter_la_passe(ligne, brouillons, passe)
            ligne.justifications = redaction.sortie.justifications
            ligne.decisions_surcharges = None
            ligne.citations = [c.model_dump() for c in redaction.sortie.citations]
            ligne.version_prompt = self._prompt.version
            ligne.modele = self._socle.nom_du_modele(self._prompt, etage=Etage.REDACTION)
            for proposee in redaction.sortie.modifications_de_contenu:
                session.add(_modification(dossier, proposee, contexte.contenus_cv, maintenant))
        return self._lire(dossier)

    def _enregistrer_les_rapports(
        self,
        dossier: str,
        brouillons: Brouillons,
        rapport: RapportVerification,
        passe: RapportPasse | BaseException,
    ) -> DossierLu:
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(DossierEnBase, dossier)
            ligne.rapport = rapport.model_dump(mode="json")
            _noter_la_passe(ligne, brouillons, passe)
        return self._lire(dossier)

    def _notifier(self, lu: DossierLu, offre: OffreVisee) -> None:
        if self._push is None:
            return
        with Session(self._engine) as session, session.begin():
            envoyer_a_tous(
                session,
                self._push,
                Notification(
                    titre="Dossier prêt à relire",
                    corps=corps_dossier_pret(offre.intitule, offre.entreprise),
                    url=f"/candidatures?{urlencode({'dossier': lu.dossier, 'vue': 'relecture'})}",
                ),
                maintenant=self._horloge.maintenant().astimezone(UTC),
            )

    # --- la base ---------------------------------------------------------------------------

    def _lire(self, dossier: str) -> DossierLu:
        with Session(self._engine) as session:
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


def _noter_la_passe(
    ligne: DossierEnBase, brouillons: Brouillons, passe: RapportPasse | BaseException
) -> None:
    """Un rapport remplace le précédent, avec l'empreinte des brouillons vérifiés ; un échec
    garde le précédent, et son empreinte qui le dit périmé, et note sa cause."""
    if isinstance(passe, BaseException):
        ligne.erreur_passe = cause(passe)
    else:
        ligne.passe = passe.model_dump(mode="json")
        ligne.empreinte_passe = empreinte_des_brouillons(brouillons)
        ligne.erreur_passe = None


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


def _variables(contexte: ContexteRedaction, offre: OffreVisee) -> dict[str, str]:
    contenus = [c for c in contexte.contenus_cv if c.langue == offre.langue]
    return {
        "claude_md": contexte.claude_md.strip(),
        "fiches_projet": fiches_en_texte(contexte.fiches_projet),
        "contenus_cv": "\n\n".join(
            f"### `{contenu.nom}`\n\n```latex\n{contenu.tex.strip()}\n```" for contenu in contenus
        ),
        "exemples": _exemples(contexte),
        "consigne_de_langue_du_template": _consigne_de_langue_du_template(contexte, offre),
    }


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


def _message(offre: OffreVisee, jour: date) -> str:
    """Le contenu variable de la requête : l'Offre, après le préfixe."""
    assert offre.langue is not None
    date_envoi = f"{jour.day} {_MOIS[offre.langue][jour.month - 1]} {jour.year}"
    lignes = [
        f"Intitulé : {offre.intitule}",
        f"Entreprise : {offre.entreprise or 'inconnue'}",
        f"Lieu : {offre.ville or 'inconnu'}",
        f"Langue de l'Offre : {NOMS_DE_LANGUE[offre.langue]}",
        f"Contrat : {offre.contrat or 'inconnu'}",
        f"Date d'envoi : {date_envoi}",
        "",
        "## Texte de l'Offre",
        "",
        offre.texte or "(Texte complet indisponible : seul le résumé ci-dessus est connu.)",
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
