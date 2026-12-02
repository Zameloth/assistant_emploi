from collections.abc import Mapping

from pydantic_ai.models import Model
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.openrouter import OpenRouterProvider

from assistant_emploi.llm.ports import Etage
from assistant_emploi.llm.prompts import Prompt


class OpenRouter:
    """Adaptateur réel du port `LLM` : un modèle OpenRouter par étage.

    OpenRouter renvoie le coût de chaque appel, que PydanticAI place dans
    `ModelResponse.provider_details["cost"]`.
    """

    def __init__(self, cle: str, modeles: Mapping[Etage, str]):
        self._fournisseur = OpenRouterProvider(api_key=cle, app_title="assistant-emploi")
        self._modeles = dict(modeles)

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        return OpenRouterModel(self._modeles[etage], provider=self._fournisseur)
