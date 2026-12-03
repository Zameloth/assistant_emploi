"""Façade MCP du service Dépôt : les outils de lecture offerts aux agents (ADR 0001).

Elle s'appuie sur le même cœur (`ServiceDepot`) que l'API interne. Elle n'offre aucun outil de
transition, de Label ni de commit : les écritures de brouillons et la compilation arrivent avec
la génération du Dossier de candidature.
"""

from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel

from assistant_emploi.depot.fichiers import Attentes, Coordonnees, SuiviCandidature
from assistant_emploi.depot.port import CandidatureInconnue
from assistant_emploi.depot.service import ServiceDepot

CHEMIN_MCP = "/mcp"
"""Le chemin de la façade sur le service Dépôt, partagé avec le helper du worker."""

HOTES_AUTORISES = ["depot:*", "localhost:*", "127.0.0.1:*", "[::1]:*"]
"""Les `Host` acceptés : le service `depot` du compose et la boucle locale (tests, healthcheck)."""


class ResumeFicheProjet(BaseModel):
    id: str
    titre: str


def creer_facade_mcp(service: ServiceDepot) -> MCPServer:
    facade = MCPServer("Dépôt emploi")

    @facade.tool()
    def lire_profil(langue: Literal["fr", "en"] = "fr") -> str:
        """Le Profil de Théo : le contenu de son CV (compétences, expériences, formation)."""
        return service.profil(langue)

    @facade.tool()
    def lire_coordonnees() -> Coordonnees:
        """Les coordonnées de Théo (`lettre_motivation/profil.tex`), pour un formulaire."""
        return service.coordonnees()

    @facade.tool()
    def lister_fiches_projet() -> list[ResumeFicheProjet]:
        """Les Fiches projet du Dépôt : leur identifiant et leur titre."""
        return [ResumeFicheProjet(id=f.id, titre=f.titre) for f in service.fiches_projet()]

    @facade.tool()
    def lire_fiche_projet(id: str) -> str:
        """Le texte entier d'une Fiche projet, par son identifiant (voir `lister_fiches_projet`)."""
        fiche = service.fiche_projet(id)
        if fiche is None:
            raise ToolError(f"Fiche projet inconnue : {id}")
        return fiche.texte

    @facade.tool()
    def lire_attentes() -> Attentes:
        """Les Attentes de Théo (`attentes.yaml`)."""
        return service.attentes()

    @facade.tool()
    def lire_claude_md() -> str:
        """Le `CLAUDE.md` du Dépôt : règles de style, liste « pas d'expérience », interdits."""
        return service.claude_md()

    @facade.tool()
    def lire_suivi_candidature(candidature: str) -> SuiviCandidature:
        """Le `suivi.yaml` d'une Candidature, par son dossier (`<Entreprise>_<date>`)."""
        try:
            return service.suivi(candidature)
        except CandidatureInconnue as erreur:
            raise ToolError(f"Candidature inconnue : {candidature}") from erreur

    return facade


def application_mcp(service: ServiceDepot):
    """L'application ASGI de la façade en HTTP, sur `CHEMIN_MCP`."""
    return creer_facade_mcp(service).streamable_http_app(
        streamable_http_path=CHEMIN_MCP,
        transport_security=TransportSecuritySettings(allowed_hosts=HOTES_AUTORISES),
    )
