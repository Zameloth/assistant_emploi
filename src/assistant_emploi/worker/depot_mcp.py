"""Branche la façade MCP du service Dépôt sur un agent PydanticAI.

Usage : `socle.agent(prompt, etage=..., toolsets=[toolset_depot(settings)])`. Les outils sont
en lecture seule (voir `assistant_emploi.depot.facade_mcp`).
"""

from pydantic_ai.mcp import MCPToolset

from assistant_emploi.config import Settings
from assistant_emploi.depot.facade_mcp import CHEMIN_MCP


def toolset_depot(settings: Settings) -> MCPToolset:
    """Le toolset MCP du service Dépôt (`DEPOT_API_URL`, chemin `CHEMIN_MCP`)."""
    return MCPToolset(f"{settings.depot_api_url.rstrip('/')}{CHEMIN_MCP}", id="depot")
