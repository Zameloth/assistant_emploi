"""Client HTTP de l'API interne du service Dépôt : l'adaptateur réel du port `Depot`."""

import httpx2
from pydantic import TypeAdapter

from assistant_emploi.depot.fichiers import (
    Attentes,
    EntrepriseCible,
    FicheProjet,
    Profil,
    SuiviCandidature,
)
from assistant_emploi.depot.port import CommitInconnu, Modifications


class ClientDepot:
    """`http` pointe sur le service Dépôt (`base_url`, par exemple `http://depot:8000`)."""

    def __init__(self, http: httpx2.Client) -> None:
        self._http = http

    def attentes(self) -> Attentes:
        return self._lire(Attentes, "/attentes")

    def entreprises_cibles(self) -> list[EntrepriseCible]:
        return self._lire(list[EntrepriseCible], "/entreprises-cibles")

    def profil(self) -> Profil:
        return self._lire(Profil, "/profil")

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
    def _valider[T](schema: type[T], reponse: httpx2.Response) -> T:
        reponse.raise_for_status()
        return TypeAdapter(schema).validate_json(reponse.content)
