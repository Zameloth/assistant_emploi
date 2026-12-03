"""Ce que l'Adéquation lit du Dépôt emploi, par la façade MCP du service Dépôt (ADR 0001).

Le Profil, les Fiches projet et les Attentes forment le préfixe stable des prompts, mis en cache
chez le fournisseur ; l'Offre vient après.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, get_args

from mcp import Client
from mcp.server.mcpserver import MCPServer

from assistant_emploi.collecte.ats.port import Langue
from assistant_emploi.config import Settings
from assistant_emploi.depot.facade_mcp import CHEMIN_MCP
from assistant_emploi.depot.fichiers import Attentes, FicheProjet


class ContexteIndisponible(RuntimeError):
    """La façade MCP du Dépôt a répondu par une erreur."""


@dataclass(frozen=True)
class Contexte:
    attentes: Attentes
    profils: Mapping[Langue, str]
    """Le contenu du CV, en français et en anglais."""
    fiches_projet: list[FicheProjet]

    def profil(self, langue: Langue | None) -> str:
        """Le Profil dans la langue de l'Offre ; en français si elle est inconnue."""
        return self.profils[langue or "fr"]


class SourceContexte(Protocol):
    """Port de lecture du contexte de l'Adéquation. Adaptateur : `ContexteMcp`."""

    async def lire(self) -> Contexte: ...


class ContexteMcp:
    """Lit le contexte par les outils de la façade MCP du Dépôt, en une session.

    `serveur` est l'URL de la façade, ou, en test, la façade elle-même (appel en mémoire).
    """

    def __init__(self, serveur: str | MCPServer):
        self._serveur = serveur

    async def lire(self) -> Contexte:
        async with Client(self._serveur) as client:
            attentes = Attentes.model_validate(await _structure(client, "lire_attentes"))
            profils = {
                langue: await _texte(client, "lire_profil", {"langue": langue})
                for langue in get_args(Langue)
            }
            resumes = (await _structure(client, "lister_fiches_projet"))["result"]
            fiches_projet = [
                FicheProjet(
                    id=resume["id"],
                    titre=resume["titre"],
                    texte=await _texte(client, "lire_fiche_projet", {"id": resume["id"]}),
                )
                for resume in resumes
            ]
        return Contexte(attentes=attentes, profils=profils, fiches_projet=fiches_projet)


def contexte_mcp(reglages: Settings) -> ContexteMcp:
    """La façade MCP du service Dépôt des réglages (`DEPOT_API_URL`)."""
    return ContexteMcp(f"{reglages.depot_api_url.rstrip('/')}{CHEMIN_MCP}")


async def _appeler(client: Client, outil: str, arguments: dict[str, Any] | None):
    resultat = await client.call_tool(outil, arguments or {})
    if resultat.is_error:
        raise ContexteIndisponible(f"{outil} : {_concatener(resultat)}")
    return resultat


async def _structure(client: Client, outil: str, arguments: dict[str, Any] | None = None) -> Any:
    return (await _appeler(client, outil, arguments)).structured_content


async def _texte(client: Client, outil: str, arguments: dict[str, Any] | None = None) -> str:
    return _concatener(await _appeler(client, outil, arguments))


def _concatener(resultat: Any) -> str:
    return "".join(getattr(bloc, "text", "") for bloc in resultat.content)
