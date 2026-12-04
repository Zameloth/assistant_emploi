"""Branche la façade MCP du service Dépôt sur un agent PydanticAI.

Usage : `socle.agent(prompt, etage=..., toolsets=[toolset_depot(settings)])` pour lire le Dépôt,
`toolset_redaction(settings)` pour écrire et compiler les brouillons du Dossier de candidature.
"""

from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset

from assistant_emploi.config import Settings
from assistant_emploi.depot.facade_mcp import CHEMIN_MCP, OUTILS_DE_REDACTION


def _facade(settings: Settings, id: str) -> MCPToolset:
    return MCPToolset(f"{settings.depot_api_url.rstrip('/')}{CHEMIN_MCP}", id=id)


def toolset_depot(settings: Settings) -> AbstractToolset:
    """Les outils de lecture de la façade MCP du service Dépôt (`DEPOT_API_URL`)."""
    return _facade(settings, "depot").filtered(
        lambda _, outil: outil.name not in OUTILS_DE_REDACTION
    )


def toolset_redaction(settings: Settings) -> AbstractToolset:
    """Les seuls outils d'écriture et de compilation des brouillons de la façade MCP."""
    return _facade(settings, "depot_redaction").filtered(
        lambda _, outil: outil.name in OUTILS_DE_REDACTION
    )
