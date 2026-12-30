"""Les outils de l'agent de rédaction : l'écriture et la compilation des brouillons par la façade
MCP du service Dépôt (ADR 0001), liées à la Candidature en cours de génération.

Les outils de la façade prennent la Candidature et la langue de l'Offre en arguments. Ici, ces
deux arguments sont retirés du schéma que voit le modèle et remplis par le code depuis les
dépendances du run (`CandidatureEnRedaction`) : l'agent n'écrit que dans la Candidature qu'il
rédige, et ne choisit pas la langue du contenu de la Variante CV.

Usage : `socle.agent(..., toolsets=[toolset_redaction(settings)],
deps_type=CandidatureEnRedaction)`, puis `agent.run(message, deps=CandidatureEnRedaction(...))`.
"""

from dataclasses import dataclass, replace
from typing import Any

from mcp.server.mcpserver import MCPServer
from pydantic_ai import RunContext
from pydantic_ai.mcp import CallToolFunc, MCPToolset
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset

from assistant_emploi.config import Settings
from assistant_emploi.depot.facade_mcp import CHEMIN_MCP, OUTILS_DE_REDACTION
from assistant_emploi.texte import Langue

ARGUMENTS_LIES = ("candidature", "langue")
"""Les arguments des outils que le code remplit et que le modèle ne voit pas."""


@dataclass(frozen=True)
class CandidatureEnRedaction:
    """Les dépendances d'un run de rédaction : la Candidature rédigée et la langue de l'Offre."""

    dossier: str
    langue: Langue

    def arguments(self) -> dict[str, str]:
        """Les valeurs des `ARGUMENTS_LIES`."""
        return {"candidature": self.dossier, "langue": self.langue}


def toolset_redaction(settings: Settings) -> AbstractToolset[CandidatureEnRedaction]:
    """Les seuls outils d'écriture et de compilation des brouillons de la façade MCP du service
    Dépôt (`DEPOT_API_URL`), liés à la Candidature du run."""
    return toolset_de_la_facade(f"{settings.depot_api_url.rstrip('/')}{CHEMIN_MCP}")


def toolset_de_la_facade(source: str | MCPServer) -> AbstractToolset[CandidatureEnRedaction]:
    """Les outils de rédaction d'une façade MCP, par son URL ou dans le processus."""
    facade = MCPToolset(
        source,
        id="depot_redaction",
        process_tool_call=_lier_a_la_candidature,
    )
    return facade.filtered(lambda _, outil: outil.name in OUTILS_DE_REDACTION).prepared(
        _masquer_les_arguments_lies
    )


async def _lier_a_la_candidature(
    ctx: RunContext[CandidatureEnRedaction],
    appeler: CallToolFunc,
    nom: str,
    arguments: dict[str, Any],
) -> Any:
    lies = ctx.deps.arguments()
    return await appeler(nom, {**arguments, **{c: lies[c] for c in _ARGUMENTS_PAR_OUTIL[nom]}})


_ARGUMENTS_PAR_OUTIL = {
    "ecrire_variante_cv": ("candidature", "langue"),
    "ecrire_lettre": ("candidature",),
    "compiler_brouillons": ("candidature",),
}


async def _masquer_les_arguments_lies(
    _: RunContext[CandidatureEnRedaction], outils: list[ToolDefinition]
) -> list[ToolDefinition]:
    return [
        replace(outil, parameters_json_schema=_sans_lies(outil.parameters_json_schema))
        for outil in outils
    ]


def _sans_lies(schema: dict[str, Any]) -> dict[str, Any]:
    proprietes = {
        cle: valeur
        for cle, valeur in schema.get("properties", {}).items()
        if cle not in ARGUMENTS_LIES
    }
    requis = [cle for cle in schema.get("required", []) if cle not in ARGUMENTS_LIES]
    return {**schema, "properties": proprietes, "required": requis}
