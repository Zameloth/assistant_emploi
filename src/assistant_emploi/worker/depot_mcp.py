"""Branche la façade MCP du service Dépôt sur un agent PydanticAI.

Usage : `socle.agent(prompt, etage=..., toolsets=[toolset_depot(settings)])`. Les outils sont
en lecture seule ; ceux qui écrivent les brouillons sont liés à une Candidature par
`assistant_emploi.redaction.outils.toolset_redaction`.
"""

from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset

from assistant_emploi.config import Settings
from assistant_emploi.depot.facade_mcp import CHEMIN_MCP, OUTILS_DE_REDACTION


def toolset_depot(settings: Settings) -> AbstractToolset:
    """Les outils de lecture de la façade MCP du service Dépôt (`DEPOT_API_URL`)."""
    facade = MCPToolset(f"{settings.depot_api_url.rstrip('/')}{CHEMIN_MCP}", id="depot")
    return facade.filtered(lambda _, outil: outil.name not in OUTILS_DE_REDACTION)
