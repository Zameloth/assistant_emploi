"""La campagne d'évaluation du matching (#9, #69) : le golden set dans le pipeline d'Adéquation.

Chaque passe évalue les Offres du golden set dans une base jetable (SQLite, créée puis effacée) :
la base du Projet ne reçoit ni Offre, ni Adéquation, ni appel LLM de la campagne. Le Profil, les
Fiches projet et les Attentes viennent du Dépôt emploi (`DEPOT_API_URL`), comme en production.
"""

import asyncio
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from opentelemetry.trace import Span
from sqlalchemy import Engine, create_engine

from assistant_emploi import models  # noqa: F401  (toutes les tables : base jetable)
from assistant_emploi.adequation.agents import PromptsAdequation
from assistant_emploi.adequation.contexte import contexte_mcp
from assistant_emploi.adequation.pipeline import PipelineAdequation
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Effort, Settings
from assistant_emploi.db import Base
from assistant_emploi.depot.fichiers import OffreLabellisee
from assistant_emploi.evaluation.metriques import (
    Dispersion,
    Metriques,
    ResultatOffre,
    calculer_metriques,
    dispersion_des_repetitions,
)
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import Etage, JournalCouts, SocleLLM
from assistant_emploi.llm.traces import identifiant_de_trace, span_de_tache

FabriqueSocle = Callable[[Engine, Settings], SocleLLM]


def _socle_de_production(engine: Engine, reglages: Settings) -> SocleLLM:
    return SocleLLM.depuis_reglages(reglages, engine)


@dataclass(frozen=True)
class Marqueurs:
    """Ce qui distingue une passe des autres dans Langfuse : de quoi comparer les expériences."""

    version_prompt_pre_tri: str
    version_prompt_complete: str
    modele_triage: str
    modele_complete: str
    effort_triage: str | None
    effort_redaction: str | None

    @property
    def effort(self) -> str:
        """L'effort de raisonnement de la passe ; « triage/rédaction » si les étages diffèrent."""
        if self.effort_triage == self.effort_redaction:
            return self.effort_triage or "defaut"
        return f"{self.effort_triage}/{self.effort_redaction}"

    @property
    def versions_prompt(self) -> str:
        return "+".join(dict.fromkeys((self.version_prompt_pre_tri, self.version_prompt_complete)))


@dataclass(frozen=True)
class Passe:
    """Une passe du golden set : un résultat par Offre, dans l'ordre du golden set."""

    resultats: list[ResultatOffre]
    marqueurs: Marqueurs
    nom_du_run: str | None = None
    traces: dict[str, str | None] = field(default_factory=dict)
    """L'identifiant de trace Langfuse de chaque Offre (id du golden set) ; vide sans Langfuse."""


async def passer_golden_set(
    offres: Sequence[OffreLabellisee],
    *,
    reglages: Settings,
    fabrique_socle: FabriqueSocle | None = None,
    horloge: Horloge | None = None,
    nom_du_run: str | None = None,
) -> Passe:
    """Passe chaque Offre du golden set dans le pipeline de production (Pré-tri, texte, Adéquation
    complète), un après l'autre. Le socle LLM suit `reglages` (`LLM_MODE`, modèles, efforts) ;
    `fabrique_socle` le remplace (tests). Aucun ATS ni page LinkedIn n'est lu : l'Offre est jugée
    sur le texte du golden set, celui que Théo a labellisé."""
    horloge = horloge or HorlogeReelle()
    with tempfile.TemporaryDirectory() as dossier:
        engine = create_engine(f"sqlite:///{Path(dossier) / 'campagne.db'}")
        Base.metadata.create_all(engine)
        try:
            socle = (fabrique_socle or _socle_de_production)(engine, reglages)
            pipeline = PipelineAdequation(
                engine=engine,
                socle=socle,
                contexte=contexte_mcp(reglages),
                registre_ats={},
                horloge=horloge,
                etage_complete=Etage(reglages.llm_etage_adequation),
            )
            prompts = PromptsAdequation.par_defaut()
            etage = Etage(reglages.llm_etage_adequation)
            marqueurs = Marqueurs(
                version_prompt_pre_tri=prompts.pre_tri.version,
                version_prompt_complete=prompts.complete.version,
                modele_triage=socle.nom_du_modele(prompts.pre_tri, etage=Etage.TRIAGE),
                modele_complete=socle.nom_du_modele(prompts.complete, etage=etage),
                effort_triage=reglages.llm_effort_triage,
                effort_redaction=reglages.llm_effort_redaction,
            )
            resultats, traces = [], {}
            for offre in offres:
                resultat, traces[offre.id] = await _mesurer(
                    offre, pipeline, engine, horloge, marqueurs, nom_du_run
                )
                resultats.append(resultat)
        finally:
            engine.dispose()
    return Passe(resultats, marqueurs, nom_du_run, traces)


def _marquer_la_trace(
    span: Span, offre: OffreLabellisee, marqueurs: Marqueurs, nom_du_run: str | None
) -> None:
    """Pose sur la trace de l'Offre ce que Langfuse filtre : le run en session, le Label et la
    configuration en métadonnées, les mêmes marqueurs en tags."""
    metadonnees = {
        "id_golden": offre.id,
        "label": offre.label.valeur,
        "effort": marqueurs.effort,
        "modele_triage": marqueurs.modele_triage,
        "modele_adequation": marqueurs.modele_complete,
        "version_prompt_pre_tri": marqueurs.version_prompt_pre_tri,
        "version_prompt_adequation_complete": marqueurs.version_prompt_complete,
    }
    for cle, valeur in metadonnees.items():
        span.set_attribute(f"langfuse.trace.metadata.{cle}", valeur)
    span.set_attribute(
        "langfuse.trace.tags",
        [
            "evaluation-matching",
            f"effort:{marqueurs.effort}",
            f"modele-triage:{marqueurs.modele_triage}",
            f"prompt:{marqueurs.versions_prompt}",
        ],
    )
    if nom_du_run:
        span.set_attribute("langfuse.session.id", nom_du_run)
    span.set_attribute("langfuse.version", marqueurs.version_prompt_complete)


async def _mesurer(
    offre: OffreLabellisee,
    pipeline: PipelineAdequation,
    engine: Engine,
    horloge: Horloge,
    marqueurs: Marqueurs,
    nom_du_run: str | None,
) -> tuple[ResultatOffre, str | None]:
    offre_id = await asyncio.to_thread(_enregistrer, offre, engine, horloge)
    with span_de_tache("evaluation_matching") as span:
        _marquer_la_trace(span, offre, marqueurs, nom_du_run)
        adequation = await pipeline.evaluer(offre_id)
        trace_id = identifiant_de_trace(span)
    appels = await asyncio.to_thread(JournalCouts(engine).appels_de_l_offre, offre_id)
    couts = [a.cout for a in appels if a.cout is not None]
    latences = [a.latence_ms for a in appels if a.latence_ms is not None]
    complete = adequation.complete
    criteres = complete.criteres if complete else []
    resultat = ResultatOffre(
        id=offre.id,
        label=offre.label.valeur,
        sans_texte_complet=not offre.texte.strip()
        or (complete is not None and not complete.texte_complet),
        elimination=adequation.etape_elimination,
        verdict=adequation.verdict,
        score=adequation.score,
        alerte_immediate=adequation.alerte_immediate,
        drapeau_incoherence=bool(complete and complete.drapeau_incoherence),
        citations=sum(len(c.citations_offre) + len(c.citations_fiches_projet) for c in criteres),
        citations_introuvables=len(complete.citations_introuvables) if complete else 0,
        cout=sum(couts, Decimal(0)) if couts else None,
        latence_ms=sum(latences) if latences else None,
    )
    return resultat, trace_id


def _enregistrer(offre: OffreLabellisee, engine: Engine, horloge: Horloge) -> int:
    from sqlalchemy.orm import Session

    with Session(engine) as session, session.begin():
        return enregistrer_offre(
            session,
            vue_le=horloge.maintenant(),
            source=offre.source,
            entreprise=offre.entreprise,
            titre=offre.intitule,
            ville=offre.lieu,
            url=str(offre.url) if offre.url else None,
            texte=offre.texte,
        ).offre.id


@dataclass(frozen=True)
class Configuration:
    """Une configuration du bake-off : le modèle de triage croisé avec l'effort de raisonnement.
    L'effort vaut pour les deux étages : le Pré-tri (triage) et l'Adéquation complète, qui tourne
    à l'étage `LLM_ETAGE_ADEQUATION` (rédaction par défaut)."""

    modele_triage: str
    effort: Effort

    def reglages(self, base: Settings) -> Settings:
        """Les réglages de la configuration. Une cassette ne garde qu'un effort : hors du mode
        `reel`, chaque effort a son dossier sous `LLM_CASSETTES`."""
        changements: dict[str, object] = {
            "llm_modele_triage": self.modele_triage,
            "llm_effort_triage": self.effort,
            "llm_effort_redaction": self.effort,
        }
        if base.llm_cassettes is not None:
            changements["llm_cassettes"] = base.llm_cassettes / self.effort
        return base.model_copy(update=changements)


@dataclass(frozen=True)
class ResultatConfiguration:
    configuration: Configuration
    passes: list[Passe]
    """Une passe par répétition."""

    @property
    def metriques(self) -> list[Metriques]:
        return [calculer_metriques(p.resultats) for p in self.passes]

    @property
    def dispersion(self) -> dict[str, Dispersion]:
        return dispersion_des_repetitions(self.metriques)


async def bake_off(
    offres: Sequence[OffreLabellisee],
    configurations: Sequence[Configuration],
    *,
    reglages: Settings,
    repetitions: int = 3,
    fabrique_socle: FabriqueSocle | None = None,
    horloge: Horloge | None = None,
    prefixe_du_run: str | None = None,
) -> list[ResultatConfiguration]:
    """Passe le golden set `repetitions` fois dans chaque configuration, l'une après l'autre.
    OpenRouter retire `temperature: 0` sur Sonnet et Haiku 5.5 : une configuration ne rend pas
    deux fois la même chose, donc une seule passe ne dit rien de sa variance (#69)."""
    resultats = []
    for configuration in configurations:
        reglages_passe = configuration.reglages(reglages)
        passes = [
            await passer_golden_set(
                offres,
                reglages=reglages_passe,
                fabrique_socle=fabrique_socle,
                horloge=horloge,
                nom_du_run=(
                    f"{prefixe_du_run}-{configuration.modele_triage}-{configuration.effort}-r{n}"
                    if prefixe_du_run
                    else None
                ),
            )
            for n in range(1, repetitions + 1)
        ]
        resultats.append(ResultatConfiguration(configuration, passes))
    return resultats
