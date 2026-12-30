"""Façade MCP du service Dépôt : les outils offerts aux agents (ADR 0001).

Elle s'appuie sur le même cœur (`ServiceDepot`) que l'API interne. Elle offre la lecture du
Profil, des Fiches projet et des Attentes, et l'écriture des brouillons du Dossier de
candidature, sans commit, avec leur compilation. Elle n'offre aucun outil de transition, de
Label ni de commit, ni les coordonnées (#120) : le code les pose dans les templates et les
formulaires, elles ne vont jamais chez le fournisseur LLM. Les descriptions des outils, qui
partent avec eux, ne nomment personne.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Literal, Protocol

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel

from assistant_emploi.depot.compilation import ResultatCompilation
from assistant_emploi.depot.fichiers import Attentes, SuiviCandidature
from assistant_emploi.depot.port import CandidatureInconnue, EcritureRefusee
from assistant_emploi.depot.service import ServiceDepot
from assistant_emploi.texte import Langue

CHEMIN_MCP = "/mcp"
"""Le chemin de la façade sur le service Dépôt, partagé avec le helper du worker."""

HOTES_AUTORISES = ["depot:*", "localhost:*", "127.0.0.1:*", "[::1]:*"]
"""Les `Host` acceptés : le service `depot` du compose et la boucle locale (tests, healthcheck)."""


OUTILS_DE_REDACTION = frozenset({"ecrire_variante_cv", "ecrire_lettre", "compiler_brouillons"})
"""Les outils d'écriture des brouillons ; tous les autres ne font que lire."""


class EcritureDeBrouillons(Protocol):
    """Ce que les outils de rédaction (`OUTILS_DE_REDACTION`) demandent au porteur des
    brouillons, avec les règles du port `Depot`."""

    def ecrire_variante_cv(
        self, dossier: str, *, langue: Langue, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str: ...

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str: ...

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]: ...


class ResumeFicheProjet(BaseModel):
    id: str
    titre: str


def creer_facade_mcp(service: ServiceDepot) -> MCPServer:
    facade = MCPServer("Dépôt emploi")

    @facade.tool()
    def lire_profil(langue: Literal["fr", "en"] = "fr") -> str:
        """Le Profil du candidat : le contenu de son CV (compétences, expériences, formation)."""
        return service.profil(langue)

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
        """Les Attentes du candidat (`attentes.yaml`)."""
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

    _offrir_la_redaction(facade, service)
    return facade


def creer_facade_de_redaction(service: EcritureDeBrouillons) -> MCPServer:
    """Les seuls outils de rédaction de la façade, sur un autre porteur de brouillons que le
    service Dépôt : le même schéma et les mêmes descriptions que l'agent voit en production."""
    facade = MCPServer("Brouillons")
    _offrir_la_redaction(facade, service)
    return facade


def _offrir_la_redaction(facade: MCPServer, service: EcritureDeBrouillons) -> None:
    @facade.tool()
    def ecrire_variante_cv(
        candidature: str, langue: Langue, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        """Écrit en brouillon, sans commit, la Variante CV de la Candidature (son dossier,
        `<Entreprise>_<date>`) : `contenu` est le fichier de contenu de base, dans la `langue`
        de l'Offre (`fr_content…` ou `eng_content…`, sans `.tex`) ; `jobtitle` et `cvaccroche`
        sont les valeurs des macros, en LaTeX. Réécrire remplace le brouillon. Renvoie son
        chemin."""
        with _erreurs_d_ecriture(candidature):
            return service.ecrire_variante_cv(
                candidature,
                langue=langue,
                contenu=contenu,
                jobtitle=jobtitle,
                cvaccroche=cvaccroche,
            )

    @facade.tool()
    def ecrire_lettre(candidature: str, macros: dict[str, str]) -> str:
        """Écrit en brouillon, sans commit, la lettre de la Candidature (son dossier,
        `<Entreprise>_<date>`) : chaque macro (`motivation`, `entreprise`, `poste`…, nom sans
        antislash) reçoit sa valeur en LaTeX, puis le template de lettre du Dépôt est chargé.
        Réécrire remplace le brouillon. Renvoie son chemin."""
        with _erreurs_d_ecriture(candidature):
            return service.ecrire_lettre(candidature, macros=macros)

    @facade.tool()
    def compiler_brouillons(candidature: str) -> list[ResultatCompilation]:
        """Compile en PDF la lettre et la Variante CV en brouillon de la Candidature : un
        résultat par document, réussi ou non, avec son nombre de pages ou l'erreur LaTeX."""
        with _erreurs_d_ecriture(candidature):
            return service.compiler_brouillons(candidature)


@contextmanager
def _erreurs_d_ecriture(candidature: str) -> Iterator[None]:
    """Une écriture refusée devient une erreur d'outil, que l'agent peut lire et corriger."""
    try:
        yield
    except CandidatureInconnue as erreur:
        raise ToolError(f"Candidature inconnue : {candidature}") from erreur
    except EcritureRefusee as erreur:
        raise ToolError(f"Écriture refusée : {erreur}") from erreur


def application_mcp(service: ServiceDepot):
    """L'application ASGI de la façade en HTTP, sur `CHEMIN_MCP`."""
    return creer_facade_mcp(service).streamable_http_app(
        streamable_http_path=CHEMIN_MCP,
        transport_security=TransportSecuritySettings(allowed_hosts=HOTES_AUTORISES),
    )
