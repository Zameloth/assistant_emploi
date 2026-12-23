from collections.abc import Mapping, Sequence

import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
from pydantic_ai.providers.openrouter import OpenRouterProvider

from assistant_emploi.llm.ports import Etage
from assistant_emploi.llm.prompts import Prompt

ORDRE_PAR_AUTEUR: Mapping[str, Sequence[str]] = {
    "anthropic": ("google-vertex", "amazon-bedrock"),
}
"""Les fournisseurs par défaut d'un auteur de modèles, quand le sien n'est pas ZDR : Anthropic
en direct ne l'est pas chez OpenRouter, Vertex et Bedrock le sont, au même prix."""


class OpenRouter:
    """Adaptateur réel du port `LLM` : un modèle OpenRouter par étage.

    OpenRouter renvoie le coût de chaque appel, que PydanticAI place dans
    `ModelResponse.provider_details["cost"]`.

    Routage : chaque étage est envoyé à une liste ordonnée de fournisseurs (`provider.order`).
    Sans cela, OpenRouter répartit les appels entre fournisseurs (Anthropic, Azure, Bedrock…)
    et le préfixe mis en cache chez l'un n'est jamais relu chez l'autre : on paie l'écriture
    du cache à chaque appel. Par défaut, un étage va au fournisseur d'origine de son modèle
    (`deepseek` pour `deepseek/…`), sauf un modèle Claude, servi par Google Vertex puis Amazon
    Bedrock (`ORDRE_PAR_AUTEUR`) ; `repli` autorise les autres en cas de panne.

    Données personnelles (ADR 0005) : chaque requête exige un fournisseur qui ne collecte pas
    les prompts (`data_collection: deny`) et ne les garde pas (`zdr`). OpenRouter filtre les
    fournisseurs avant de router : le repli ne contourne pas la règle, et sans fournisseur
    conforme la requête échoue.
    """

    def __init__(
        self,
        cle: str,
        modeles: Mapping[Etage, str],
        *,
        fournisseurs: Mapping[Etage, Sequence[str]] | None = None,
        repli: bool = True,
        http_client: httpx2.AsyncClient | None = None,
    ):
        self._fournisseur = OpenRouterProvider(
            api_key=cle, app_title="assistant-emploi", http_client=http_client
        )
        self._modeles = dict(modeles)
        self._fournisseurs = dict(fournisseurs or {})
        self._repli = repli

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        nom = self._modeles[etage]
        auteur = nom.split("/")[0]
        ordre = list(self._fournisseurs.get(etage) or ORDRE_PAR_AUTEUR.get(auteur, [auteur]))
        reglages = OpenRouterModelSettings(
            openrouter_provider={
                "order": ordre,
                "allow_fallbacks": self._repli,
                "data_collection": "deny",
                "zdr": True,
            }
        )
        return OpenRouterModel(nom, provider=self._fournisseur, settings=reglages)
