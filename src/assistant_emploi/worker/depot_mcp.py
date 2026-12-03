"""Branche la façade MCP du service Dépôt sur un agent PydanticAI.

Usage : `socle.agent(prompt, etage=..., toolsets=[toolset_depot(settings)])`. Les outils sont
en lecture seule (voir `assistant_emploi.depot.facade_mcp`).
"""

from pydantic_ai.mcp import MCPToolset

from assistant_emploi.config import Settings


def toolset_depot(settings: Settings) -> MCPToolset:
    """Le toolset MCP du service Dépôt (`DEPOT_API_URL`, chemin `/mcp`)."""
    return MCPToolset(f"{settings.depot_api_url.rstrip('/')}/mcp", id="depot")
