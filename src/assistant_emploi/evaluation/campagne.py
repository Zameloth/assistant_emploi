"""La campagne d'évaluation du matching (#9, #69) : le golden set dans le pipeline d'Adéquation.

Chaque passe évalue les Offres du golden set dans une base jetable (SQLite, créée puis effacée) :
la base du Projet ne reçoit ni Offre, ni Adéquation, ni appel LLM de la campagne. Le Profil, les
Fiches projet et les Attentes viennent du Dépôt emploi (`DEPOT_API_URL`), comme en production.
"""

import asyncio
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from pydantic_ai.exceptions import UnexpectedModelBehavior
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from assistant_emploi import models  # noqa: F401  (toutes les tables : base jetable)
from assistant_emploi.adequation.agents import PromptsAdequation
from assistant_emploi.adequation.contexte import contexte_mcp
from assistant_emploi.adequation.pipeline import (
    PipelineAdequation,
    reglages_de_l_adequation_complete,
)
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Effort, Settings
from assistant_emploi.db import Base
from assistant_emploi.depot.fichiers import OffreLabellisee
from assistant_emploi.evaluation.langfuse_campagne import (
    DatasetCree,
    attributs_de_trace,
    attributs_experience,
    attributs_racine,
    attributs_racine_echec,
    id_experience,
)
from assistant_emploi.evaluation.marqueurs import Marqueurs
from assistant_emploi.evaluation.metriques import (
    Dispersion,
    Metriques,
    ResultatOffre,
    calculer_metriques,
    dispersion_des_repetitions,
)
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import JournalCouts, SocleLLM
from assistant_emploi.llm.traces import identifiant_de_trace, propager_attributs, span_de_tache
from assistant_emploi.redaction.donnees_personnelles import pseudonymes_des_reglages

FabriqueSocle = Callable[[Engine, Settings], SocleLLM]


def _socle_de_production(engine: Engine, reglages: Settings) -> SocleLLM:
    return SocleLLM.depuis_reglages(
        reglages, engine, pseudonymes=pseudonymes_des_reglages(reglages)
    )


@dataclass(frozen=True)
class Passe:
    """Une passe du golden set : un résultat par Offre, dans l'ordre du golden set."""

    resultats: list[ResultatOffre]
    marqueurs: Marqueurs
    seuil_alerte_immediate_actuel: float
    """Le `seuil_alerte_immediate` d'`attentes.yaml` pendant la passe : la précision de l'Alerte
    immédiate se mesure à ce seuil."""
    nom_du_run: str | None = None
    experience_id: str | None = None
    """L'identifiant de l'expérience Langfuse du run, où se rattachent ses scores."""


Noter = Callable[["Passe"], None]
"""Appelé à la fin de chaque passe (les scores Langfuse) : une campagne interrompue garde ceux
des passes finies."""


async def passer_golden_set(
    offres: Sequence[OffreLabellisee],
    *,
    reglages: Settings,
    fabrique_socle: FabriqueSocle | None = None,
    horloge: Horloge | None = None,
    nom_du_run: str | None = None,
    dataset: DatasetCree | None = None,
    noter: Noter | None = None,
    prompts: PromptsAdequation | None = None,
) -> Passe:
    """Passe chaque Offre du golden set dans le pipeline de production (Pré-tri, texte, Adéquation
    complète), un après l'autre. Le socle LLM suit `reglages` (`LLM_MODE`, modèles, efforts) ;
    `fabrique_socle` le remplace (tests). Aucun ATS ni page LinkedIn n'est lu : l'Offre est jugée
    sur le texte du golden set, celui que l'utilisateur a labellisé. Avec `nom_du_run`, la trace de
    chaque Offre porte les attributs de l'expérience Langfuse de ce nom (liée à ce `dataset`).
    `noter` reçoit la passe finie. `prompts` remplace les prompts du pipeline (par défaut ceux du
    dépôt) : le coût du Pré-tri se compte sur le prompt de Pré-tri que le pipeline utilise."""
    horloge = horloge or HorlogeReelle()
    prompts = prompts or PromptsAdequation.par_defaut()
    marqueurs = Marqueurs.depuis_reglages(reglages, prompts)
    contexte = contexte_mcp(reglages)
    seuil = (await contexte.lire()).attentes.seuil_alerte_immediate
    with tempfile.TemporaryDirectory() as dossier:
        engine = create_engine(f"sqlite:///{Path(dossier) / 'campagne.db'}")
        Base.metadata.create_all(engine)
        try:
            pipeline = PipelineAdequation(
                engine=engine,
                socle=(fabrique_socle or _socle_de_production)(engine, reglages),
                contexte=contexte,
                registre_ats={},
                horloge=horloge,
                prompts=prompts,
                **reglages_de_l_adequation_complete(reglages),
            )
            resultats = [
                await _mesurer(
                    offre,
                    pipeline,
                    engine,
                    horloge,
                    marqueurs,
                    nom_du_run,
                    dataset,
                    prompts.pre_tri.nom,
                )
                for offre in offres
            ]
        finally:
            engine.dispose()
    passe = Passe(
        resultats,
        marqueurs,
        seuil,
        nom_du_run,
        experience_id=id_experience(nom_du_run, dataset) if nom_du_run else None,
    )
    if noter is not None:
        noter(passe)
    return passe


async def _mesurer(
    offre: OffreLabellisee,
    pipeline: PipelineAdequation,
    engine: Engine,
    horloge: Horloge,
    marqueurs: Marqueurs,
    nom_du_run: str | None,
    dataset: DatasetCree | None,
    tache_pre_tri: str,
) -> ResultatOffre:
    """`tache_pre_tri` : le nom du prompt de Pré-tri, la tâche de ses appels dans le journal."""
    offre_id = await asyncio.to_thread(_enregistrer, offre, engine, horloge)
    with span_de_tache("evaluation_matching") as span:
        attributs = attributs_de_trace(offre, marqueurs, nom_du_run)
        if nom_du_run:
            attributs |= attributs_experience(
                offre,
                marqueurs,
                nom_du_run=nom_du_run,
                dataset=dataset,
                root_observation_id=format(span.get_span_context().span_id, "016x"),
            )
        try:
            with propager_attributs(span, attributs):
                adequation = await pipeline.evaluer(offre_id)
        except UnexpectedModelBehavior as erreur:
            # La sortie du modèle reste refusée par le schéma après la relance : un défaut du
            # modèle, que la campagne mesure (une erreur d'API, elle, arrête la campagne).
            span.set_attributes(attributs_racine_echec(offre, erreur))
            adequation = None
        else:
            span.set_attributes(attributs_racine(offre, adequation))
    trace_id = identifiant_de_trace(span)
    span_racine_id = format(span.get_span_context().span_id, "016x") if trace_id else None
    appels = await asyncio.to_thread(JournalCouts(engine).appels_de_l_offre, offre_id)
    couts = [a.cout for a in appels if a.cout is not None]
    latences = [a.latence_ms for a in appels if a.latence_ms is not None]
    cout = sum(couts, Decimal(0)) if couts else None
    couts_pre_tri = [a.cout for a in appels if a.tache == tache_pre_tri and a.cout is not None]
    cout_pre_tri = sum(couts_pre_tri, Decimal(0)) if couts_pre_tri else None
    latence_ms = sum(latences) if latences else None
    if adequation is None:
        return ResultatOffre(
            id=offre.id,
            label=offre.label.valeur,
            motif_eliminatoire=offre.label.eliminee,
            sans_texte_complet=not offre.texte.strip(),
            partiel=_extrait(offre),
            echec_sortie=True,
            cout=cout,
            cout_pre_tri=cout_pre_tri,
            latence_ms=latence_ms,
            trace_id=trace_id,
            span_racine_id=span_racine_id,
        )
    complete = adequation.complete
    criteres = complete.criteres if complete else []
    return ResultatOffre(
        id=offre.id,
        label=offre.label.valeur,
        motif_eliminatoire=offre.label.eliminee,
        sans_texte_complet=not offre.texte.strip()
        or (complete is not None and not complete.texte_complet and not offre.texte_partiel),
        partiel=_extrait(offre),
        elimination=adequation.etape_elimination,
        verdict=adequation.verdict,
        score=adequation.score,
        alerte_immediate=adequation.alerte_immediate,
        drapeau_incoherence=bool(complete and complete.drapeau_incoherence),
        citations=sum(len(c.citations_offre) + len(c.citations_fiches_projet) for c in criteres),
        citations_introuvables=len(complete.citations_introuvables) if complete else 0,
        cout=cout,
        cout_pre_tri=cout_pre_tri,
        latence_ms=latence_ms,
        trace_id=trace_id,
        span_racine_id=span_racine_id,
    )


def _extrait(offre: OffreLabellisee) -> bool:
    """Le texte du golden set n'est qu'un extrait : l'Offre est mesurée, et résumée à part."""
    return offre.texte_partiel and bool(offre.texte.strip())


def _enregistrer(offre: OffreLabellisee, engine: Engine, horloge: Horloge) -> int:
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
            texte_partiel=offre.texte_partiel,
        ).offre.id


SEPARATEUR_HEBERGEUR = "@"


def separer_hebergeur(modele: str) -> tuple[str, str | None]:
    """`deepseek/deepseek-v4.1-flash-1017@deepinfra` : le modèle OpenRouter et l'hébergeur
    imposé. Sans `@`, aucun hébergeur : le fournisseur d'origine du modèle."""
    nom, separateur, hebergeur = modele.partition(SEPARATEUR_HEBERGEUR)
    if not nom or (separateur and (not hebergeur or SEPARATEUR_HEBERGEUR in hebergeur)):
        raise ValueError(f"modèle {modele!r} refusé : modele ou modele@hebergeur")
    return nom, hebergeur or None


@dataclass(frozen=True)
class Configuration:
    """Une configuration du bake-off : le modèle et l'effort de raisonnement du Pré-tri, le
    modèle et l'effort de l'Adéquation complète (deux efforts indépendants : le Pré-tri peut
    tourner à `low` quand l'Adéquation complète demande `high`).

    Un modèle peut imposer son hébergeur OpenRouter (`modele@hebergeur`), pour un modèle ouvert
    que des dizaines d'hébergeurs servent (DeepSeek) : sans cela, ses appels se répartiraient
    entre eux. L'hébergeur imposé coupe le repli de toute la configuration : une panne ne doit
    ni envoyer le Profil à un hébergeur non choisi, ni mélanger deux hébergeurs dans une mesure.

    La campagne ne rédige rien : son étage « rédaction » ne sert qu'à l'Adéquation complète, qui
    y prend son modèle et son effort. La rédaction des lettres, Réponses et Passe de
    vérification (`LLM_EFFORT_REDACTION` hors Adéquation) reste hors campagne (#14)."""

    modele_pre_tri: str
    modele_adequation: str
    effort_pre_tri: Effort
    effort_adequation: Effort

    @property
    def dossier_de_cassettes(self) -> str:
        """Le sous-dossier de `LLM_CASSETTES` de la configuration : une cassette ne garde qu'un
        effort. `<effort>` quand les deux passes ont le même (les cassettes enregistrées avec un
        effort commun restent valables), sinon `<effort pré-tri>-<effort adéquation>`."""
        if self.effort_pre_tri == self.effort_adequation:
            return self.effort_pre_tri
        return f"{self.effort_pre_tri}-{self.effort_adequation}"

    def reglages(self, base: Settings) -> Settings:
        """Les réglages de la configuration. Hors du mode `reel`, chaque couple d'efforts a son
        dossier sous `LLM_CASSETTES` (`dossier_de_cassettes`)."""
        modele_pre_tri, hebergeur_pre_tri = separer_hebergeur(self.modele_pre_tri)
        modele_adequation, hebergeur_adequation = separer_hebergeur(self.modele_adequation)
        changements: dict[str, object] = {
            "llm_modele_triage": modele_pre_tri,
            "llm_modele_redaction": modele_adequation,
            # Toujours posés : le routage du worker (`LLM_FOURNISSEURS_*`) vaut pour ses
            # modèles, pas pour ceux du bake-off.
            "llm_fournisseurs_triage": [hebergeur_pre_tri] if hebergeur_pre_tri else None,
            "llm_fournisseurs_redaction": [hebergeur_adequation] if hebergeur_adequation else None,
            "llm_effort_triage": self.effort_pre_tri,
            "llm_effort_redaction": self.effort_adequation,
            "llm_etage_adequation": "redaction",
            # Les deux efforts de la configuration seuls : pas celui du worker.
            "llm_effort_adequation": None,
        }
        if hebergeur_pre_tri or hebergeur_adequation:
            changements["llm_fournisseurs_repli"] = False
        if base.llm_cassettes is not None:
            changements["llm_cassettes"] = base.llm_cassettes / self.dossier_de_cassettes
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
    dataset: DatasetCree | None = None,
    noter: Noter | None = None,
) -> list[ResultatConfiguration]:
    """Passe le golden set `repetitions` fois dans chaque configuration, l'une après l'autre.
    OpenRouter retire `temperature: 0` sur Sonnet et Haiku 5.5 : une configuration ne rend pas
    deux fois la même chose, donc une seule passe ne dit rien de sa variance (#69)."""
    resultats = []
    for configuration in configurations:
        reglages_passe = configuration.reglages(reglages)
        marqueurs = Marqueurs.depuis_reglages(reglages_passe)
        passes = [
            await passer_golden_set(
                offres,
                reglages=reglages_passe,
                fabrique_socle=fabrique_socle,
                horloge=horloge,
                nom_du_run=prefixe_du_run and marqueurs.nom_du_run(prefixe_du_run, n),
                dataset=dataset,
                noter=noter,
            )
            for n in range(1, repetitions + 1)
        ]
        resultats.append(ResultatConfiguration(configuration, passes))
    return resultats
