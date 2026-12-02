"""Client HTTP de l'API interne du service Dépôt : l'adaptateur réel du port `Depot`."""

from pathlib import Path

import httpx
from pydantic import TypeAdapter

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import (
    Attentes,
    Coordonnees,
    DepotFileError,
    EntrepriseCible,
    FicheProjet,
    SuiviCandidature,
)
from assistant_emploi.depot.port import CommitInconnu, Modifications


class ClientDepot:
    """`http` pointe sur le service Dépôt (`base_url`, par exemple `http://depot:8000`)."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def attentes(self) -> Attentes:
        return self._lire(Attentes, "/attentes")

    def entreprises_cibles(self) -> list[EntrepriseCible]:
        return self._lire(list[EntrepriseCible], "/entreprises-cibles")

    def coordonnees(self) -> Coordonnees:
        return self._lire(Coordonnees, "/coordonnees")

    def fiches_projet(self) -> list[FicheProjet]:
        return self._lire(list[FicheProjet], "/fiches-projet")

    def suivis(self) -> dict[str, SuiviCandidature]:
        return self._lire(dict[str, SuiviCandidature], "/candidatures/suivis")

    def modifications_depuis(self, commit: str | None) -> Modifications:
        parametres = {} if commit is None else {"depuis": commit}
        reponse = self._http.get("/modifications", params=parametres)
        if reponse.status_code == 404:
            raise CommitInconnu(commit)
        return self._valider(Modifications, reponse)

    def _lire[T](self, schema: type[T], chemin: str) -> T:
        return self._valider(schema, self._http.get(chemin))

    @staticmethod
    def _valider[T](schema: type[T], reponse: httpx.Response) -> T:
        json = reponse.headers.get("content-type", "").startswith("application/json")
        corps = reponse.json() if reponse.status_code == 500 and json else {}
        if corps.get("erreur") == "fichier_invalide":
            raise DepotFileError(Path(corps["chemin"]), corps["detail"])
        reponse.raise_for_status()
        return TypeAdapter(schema).validate_json(reponse.content)


def client_depot(settings: Settings, transport: httpx.BaseTransport | None = None) -> ClientDepot:
    """Le client du service Dépôt de l'environnement (`DEPOT_API_URL`, `DEPOT_TIMEOUT_API`)."""
    return ClientDepot(
        httpx.Client(
            base_url=settings.depot_api_url,
            timeout=settings.depot_timeout_api,
            transport=transport,
        )
    )
