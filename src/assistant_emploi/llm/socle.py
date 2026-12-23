import asyncio
import time
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from decimal import Decimal
from typing import Any, get_args

from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings
from sqlalchemy import Engine

from assistant_emploi.config import Effort, Settings
from assistant_emploi.llm.cassettes import EFFORT_INCONNU, Cassettes
from assistant_emploi.llm.couts import JournalCouts, Tokens
from assistant_emploi.llm.openrouter import OpenRouter
from assistant_emploi.llm.ports import Appel, Etage, SourceModeles
from assistant_emploi.llm.prompts import Prompt
from assistant_emploi.llm.pseudonymes import (
    DonneesPersonnelles,
    ModelePseudonymise,
    Pseudonymes,
    SourcePseudonymes,
)
from assistant_emploi.llm.traces import (
    annoter_cout,
    annoter_effort_inconnu,
    annoter_span_courant,
)


class _ModeleJournalise(WrapperModel):
    """Enregistre le coût de chaque réponse du modèle enveloppé."""

    def __init__(self, modele: Model, *, appel: Appel, couts: JournalCouts, offre_id: int | None):
        super().__init__(modele)
        self._appel = appel
        self._couts = couts
        self._offre_id = offre_id

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        self._verifier_effort(model_settings)
        annoter_span_courant(self._appel)
        debut = time.perf_counter()
        reponse = await super().request(messages, model_settings, model_request_parameters)
        await self._journaliser(reponse, debut)
        return reponse

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        self._verifier_effort(model_settings)
        annoter_span_courant(self._appel)
        debut = time.perf_counter()
        async with super().request_stream(
            messages, model_settings, model_request_parameters, run_context
        ) as flux:
            yield flux
        # Le coût n'est connu qu'à la fin du flux, dans sa réponse finale.
        await self._journaliser(flux.get(), debut)

    def _verifier_effort(self, model_settings: ModelSettings | None) -> None:
        """L'effort se règle à `socle.agent`, pas au run : sinon le journal noterait un autre
        effort que celui qui part au fournisseur."""
        demande = (model_settings or {}).get("thinking")
        if demande != self._appel.effort:
            raise ValueError(
                f"effort {demande!r} demandé au run, celui de l'agent est {self._appel.effort!r} : "
                "l'effort se règle dans `socle.agent(model_settings=...)`"
            )

    async def _journaliser(self, reponse: ModelResponse, debut: float) -> None:
        latence_ms = round((time.perf_counter() - debut) * 1000)
        appel = self._appel
        if (reponse.provider_details or {}).get(EFFORT_INCONNU):
            # Réponse d'une cassette sans effort enregistré : on ne sait pas à quel effort elle
            # a été produite.
            appel = replace(appel, effort=None)
            annoter_effort_inconnu()
        cout = _cout(reponse)
        if cout is not None:
            annoter_cout(cout)
        await asyncio.to_thread(
            self._couts.enregistrer,
            appel,
            cout,
            latence_ms=latence_ms,
            offre_id=self._offre_id,
            tokens=_tokens(reponse),
        )


def _sans_donnees_personnelles() -> Pseudonymes:
    return Pseudonymes(DonneesPersonnelles(), avec_les_recruteurs=False)


def _cout(reponse: ModelResponse) -> Decimal | None:
    """Le coût renvoyé par OpenRouter, en `Decimal` exact depuis sa forme décimale JSON."""
    cout = (reponse.provider_details or {}).get("cost")
    return None if cout is None else Decimal(str(cout))


def _verifier_effort_autorise(effort: object) -> None:
    if effort not in get_args(Effort):
        raise ValueError(f"effort {effort!r} refusé : low, medium ou high")


def _tokens(reponse: ModelResponse) -> Tokens:
    usage = reponse.usage
    return Tokens(
        entree=usage.input_tokens,
        sortie=usage.output_tokens,
        raisonnement=usage.output_reasoning_tokens,
        cache_lus=usage.cache_read_tokens,
        cache_ecrits=usage.cache_write_tokens,
    )


class SocleLLM:
    """Point d'entrée unique des agents : construit un agent PydanticAI sur le modèle d'un étage.

    Chaque appel du modèle est journalisé avec son coût, par étage et par tâche (le nom du
    prompt). Chaque trace porte la tâche, la version du prompt, l'étage et le modèle ; l'export
    des traces se règle une fois par processus (`traces_du_processus`).

    Avec `pseudonymes`, le fournisseur ne reçoit que des jetons à la place des données
    personnelles du candidat, et l'agent reçoit les vraies valeurs (`ModelePseudonymise`, #120).
    Les traces Langfuse, prises autour de l'agent, gardent les vraies valeurs : elles restent
    sur le tailnet (ADR 0004).
    """

    def __init__(
        self,
        modeles: SourceModeles,
        couts: JournalCouts,
        *,
        efforts: Mapping[Etage, Effort] | None = None,
        pseudonymes: SourcePseudonymes | None = None,
    ):
        for effort in (efforts or {}).values():
            _verifier_effort_autorise(effort)
        self._modeles = modeles
        self._couts = couts
        self._efforts = dict(efforts or {})
        self._pseudonymes = pseudonymes

    @classmethod
    def depuis_reglages(
        cls, reglages: Settings, engine: Engine, *, pseudonymes: SourcePseudonymes | None
    ) -> "SocleLLM":
        """Assemble le socle selon `LLM_MODE` : `reel`, `cassette` (sans clé), `enregistrement`.

        `pseudonymes` est obligatoire, pour qu'aucun appelant n'oublie la pseudonymisation :
        en production, `redaction.donnees_personnelles.pseudonymes_des_reglages(reglages)` (ou
        `pseudonymes_du_depot(depot)` avec le Dépôt du processus) ; `None` seulement là où
        aucune donnée personnelle ne part (un test).
        """
        return cls(
            modeles=source_modeles(reglages),
            couts=JournalCouts(engine),
            efforts={
                Etage.TRIAGE: reglages.llm_effort_triage,
                Etage.REDACTION: reglages.llm_effort_redaction,
            },
            pseudonymes=pseudonymes,
        )

    def nom_du_modele(self, prompt: Prompt, *, etage: Etage) -> str:
        """Le modèle qui sert cet étage, tel qu'il est enregistré avec chaque résultat."""
        return self._modeles.modele(etage, prompt).model_name

    def agent[SortieT](
        self,
        prompt: Prompt,
        *,
        etage: Etage,
        output_type: type[SortieT] = str,
        variables: Mapping[str, str] | None = None,
        cache_prefixe: bool | None = None,
        model_settings: ModelSettings | None = None,
        offre_id: int | None = None,
        **options: Any,
    ) -> Agent[Any, SortieT]:
        """Un agent dont les instructions sont le `prompt` rendu avec ses `variables`.

        Préfixe mis en cache : les instructions rendues (Profil, Attentes, Fiches projet…) et
        les définitions d'outils forment le préfixe stable des requêtes. Le contenu qui varie
        d'un appel à l'autre (l'Offre, l'email) ne va pas dans `variables` : il est passé à
        `agent.run(...)`, après le préfixe. Avec `cache_prefixe`, ce préfixe est mis en cache
        chez le fournisseur (lecture à ~0,1× du prix d'entrée), mais pas la conversation, qui
        n'est jamais relue. Par défaut, le cache est actif à l'étage `triage`, où le même
        préfixe sert à des centaines d'Offres, et inactif à `redaction`.

        `model_settings` (température…) et `options` (outils, `deps_type`, toolsets…) sont
        transmis à `pydantic_ai.Agent`. `offre_id` rattache chaque appel du journal des coûts à
        l'Offre traitée, pour le coût par Offre.
        """
        source = self._modeles.modele(etage, prompt)
        reglages = ModelSettings(**(model_settings or {}))
        effort = reglages.pop("thinking", None)
        if effort is None:
            effort = self._efforts.get(etage)
        if effort is not None:
            _verifier_effort_autorise(effort)
            reglages["thinking"] = effort
        appel = Appel(
            tache=prompt.nom,
            version_prompt=prompt.version,
            etage=etage,
            modele=source.model_name,
            effort=effort,
        )
        modele: Model = _ModeleJournalise(source, appel=appel, couts=self._couts, offre_id=offre_id)
        # Même sans pseudonymes, l'enveloppe retire les marques des passages `en_clair`.
        modele = ModelePseudonymise(modele, self._pseudonymes or _sans_donnees_personnelles)
        if cache_prefixe if cache_prefixe is not None else etage == Etage.TRIAGE:
            reglages["cache"] = {"messages": False}
        return Agent(
            modele,
            output_type=output_type,
            instructions=prompt.rendre(**(variables or {})),
            metadata=asdict(appel),
            model_settings=reglages or None,
            **options,
        )


def source_modeles(reglages: Settings) -> SourceModeles:
    modeles = {
        Etage.TRIAGE: reglages.llm_modele_triage,
        Etage.REDACTION: reglages.llm_modele_redaction,
    }
    reel = None
    if reglages.llm_mode != "cassette":
        cle = reglages.openrouter_api_key.get_secret_value() if reglages.openrouter_api_key else ""
        if not cle:
            raise ValueError(f"LLM_MODE={reglages.llm_mode} exige OPENROUTER_API_KEY")
        reel = OpenRouter(
            cle,
            modeles,
            fournisseurs={
                Etage.TRIAGE: reglages.llm_fournisseurs_triage or [],
                Etage.REDACTION: reglages.llm_fournisseurs_redaction or [],
            },
            repli=reglages.llm_fournisseurs_repli,
        )
        if reglages.llm_mode == "reel":
            return reel
    if reglages.llm_cassettes is None:
        raise ValueError(f"LLM_MODE={reglages.llm_mode} exige LLM_CASSETTES (chemin absolu)")
    return Cassettes(reglages.llm_cassettes, modeles, enregistreur=reel)
