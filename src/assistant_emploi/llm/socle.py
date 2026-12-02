from collections.abc import Mapping
from typing import Any

from opentelemetry.trace import TracerProvider
from pydantic_ai import Agent
from pydantic_ai.capabilities.instrumentation import Instrumentation
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.instrumented import InstrumentationSettings
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings
from sqlalchemy import Engine

from assistant_emploi.llm.cassettes import Cassettes
from assistant_emploi.llm.couts import JournalCouts
from assistant_emploi.llm.openrouter import OpenRouter
from assistant_emploi.llm.ports import Etage, SourceModeles
from assistant_emploi.llm.prompts import Prompt
from assistant_emploi.llm.reglages import ReglagesLLM
from assistant_emploi.llm.traces import configurer_traces


class _ModeleJournalise(WrapperModel):
    """Enregistre le coût de chaque réponse du modèle enveloppé."""

    def __init__(self, modele: Model, *, etage: Etage, prompt: Prompt, couts: JournalCouts):
        super().__init__(modele)
        self._etage = etage
        self._prompt = prompt
        self._couts = couts

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        reponse = await super().request(messages, model_settings, model_request_parameters)
        self._couts.enregistrer(
            etage=self._etage,
            tache=self._prompt.nom,
            version_prompt=self._prompt.version,
            modele=reponse.model_name or self.model_name,
            cout=(reponse.provider_details or {}).get("cost"),
        )
        return reponse


class SocleLLM:
    """Point d'entrée unique des agents : construit un agent PydanticAI sur le modèle d'un étage.

    Chaque appel du modèle est journalisé avec son coût, par étage et par tâche (le nom du
    prompt). Chaque trace porte la tâche, la version du prompt, l'étage et le modèle.
    """

    def __init__(
        self,
        modeles: SourceModeles,
        couts: JournalCouts,
        traces: TracerProvider | None = None,
    ):
        self._modeles = modeles
        self._couts = couts
        self._traces = traces

    @classmethod
    def depuis_reglages(cls, reglages: ReglagesLLM, engine: Engine) -> "SocleLLM":
        """Assemble le socle selon `LLM_MODE` : `reel`, `cassette` (sans clé), `enregistrement`."""
        return cls(
            modeles=_source_modeles(reglages),
            couts=JournalCouts(engine),
            traces=configurer_traces(reglages),
        )

    def agent[SortieT](
        self,
        prompt: Prompt,
        *,
        etage: Etage,
        output_type: type[SortieT] = str,
        variables: Mapping[str, str] | None = None,
        **options: Any,
    ) -> Agent[Any, SortieT]:
        """Un agent dont les instructions sont le `prompt` rendu avec ses `variables`.

        `options` est transmis tel quel à `pydantic_ai.Agent` (outils, `deps_type`, réglages…).
        """
        modele = _ModeleJournalise(
            self._modeles.modele(etage, prompt), etage=etage, prompt=prompt, couts=self._couts
        )
        capacites = list(options.pop("capabilities", None) or [])
        if self._traces is not None:
            capacites.append(
                Instrumentation(settings=InstrumentationSettings(tracer_provider=self._traces))
            )
        return Agent(
            modele,
            output_type=output_type,
            instructions=prompt.rendre(**(variables or {})),
            metadata={
                "tache": prompt.nom,
                "version_prompt": prompt.version,
                "etage": str(etage),
                "modele": modele.model_name,
            },
            capabilities=capacites,
            **options,
        )


def _source_modeles(reglages: ReglagesLLM) -> SourceModeles:
    if reglages.llm_mode == "cassette":
        return Cassettes(reglages.llm_cassettes, reglages.modeles)
    cle = reglages.openrouter_api_key.get_secret_value() if reglages.openrouter_api_key else ""
    if not cle:
        raise ValueError(f"LLM_MODE={reglages.llm_mode} exige OPENROUTER_API_KEY")
    reel = OpenRouter(cle, reglages.modeles)
    if reglages.llm_mode == "enregistrement":
        return Cassettes(reglages.llm_cassettes, reglages.modeles, enregistreur=reel)
    return reel
