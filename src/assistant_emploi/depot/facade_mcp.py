"""Façade MCP du service Dépôt : les outils de lecture offerts aux agents (ADR 0001).

Elle s'appuie sur le même cœur (`ServiceDepot`) que l'API interne. Elle n'offre aucun outil de
transition, de Label ni de commit : les écritures de brouillons et la compilation arrivent avec
la génération du Dossier de candidature.
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from assistant_emploi.depot.fichiers import Attentes, Coordonnees, SuiviCandidature
from assistant_emploi.depot.service import ServiceDepot


def creer_facade_mcp(service: ServiceDepot) -> MCPServer:
    facade = MCPServer("Dépôt emploi")

    @facade.tool()
    def lire_profil() -> Coordonnees:
        """Le Profil de Théo : identité et coordonnées de `lettre_motivation/profil.tex`."""
        return service.coordonnees()

    @facade.tool()
    def lister_fiches_projet() -> list[dict[str, str]]:
        """Les Fiches projet du Dépôt : leur identifiant et leur titre."""
        return [{"id": fiche.id, "titre": fiche.titre} for fiche in service.fiches_projet()]

    @facade.tool()
    def lire_fiche_projet(id: str) -> str:
        """Le texte entier d'une Fiche projet, par son identifiant (voir `lister_fiches_projet`)."""
        for fiche in service.fiches_projet():
            if fiche.id == id:
                return fiche.texte
        raise ToolError(f"Fiche projet inconnue : {id}")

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
        suivis = service.suivis()
        if candidature not in suivis:
            raise ToolError(f"Candidature inconnue : {candidature}")
        return suivis[candidature]

    return facade
