"""Client HTTP de l'API interne du service Dépôt : l'adaptateur réel du port `Depot`."""

from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote

import httpx
from pydantic import TypeAdapter

from assistant_emploi.config import Settings
from assistant_emploi.depot.compilation import ResultatCompilation
from assistant_emploi.depot.fichiers import (
    Attentes,
    Brouillons,
    ContenuCv,
    Coordonnees,
    DepotFileError,
    EntrepriseCible,
    Evenement,
    FicheProjet,
    LettreValidee,
    SuiviCandidature,
)
from assistant_emploi.depot.port import (
    CandidatureInconnue,
    CommitInconnu,
    EcritureRefusee,
    EcrituresBloquees,
    Modifications,
    NouvelleCandidature,
    SourcesACompiler,
    Transition,
    VarianteCv,
    verifier_nom_de_dossier,
)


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

    def claude_md(self) -> str:
        reponse = self._http.get("/claude-md")
        self._verifier(reponse)
        return reponse.text

    def contenus_cv(self) -> list[ContenuCv]:
        return self._lire(list[ContenuCv], "/contenus-cv")

    def compiler(self, lettre_tex: str, cv_tex: str) -> list[ResultatCompilation]:
        sources = SourcesACompiler(lettre_tex=lettre_tex, cv_tex=cv_tex)
        reponse = self._http.post("/compilation", json=sources.model_dump(), timeout=None)
        return self._valider(list[ResultatCompilation], reponse)

    def suivis(self) -> dict[str, SuiviCandidature]:
        return self._lire(dict[str, SuiviCandidature], "/candidatures/suivis")

    def suivi(self, dossier: str) -> SuiviCandidature:
        reponse = self._http.get(f"{_candidature(dossier)}/suivi")
        return self._valider(SuiviCandidature, reponse)

    def creer_candidature(self, nouvelle: NouvelleCandidature) -> str:
        reponse = self._http.post("/candidatures", json=nouvelle.model_dump(mode="json"))
        return self._valider(dict[str, str], reponse)["dossier"]

    def ajouter_evenement(self, dossier: str, evenement: Evenement) -> None:
        chemin = f"{_candidature(dossier)}/evenements"
        self._verifier(self._http.post(chemin, json=evenement.model_dump(mode="json")))

    def appliquer_transition(self, dossier: str, transition: Transition) -> None:
        chemin = f"{_candidature(dossier)}/transitions"
        self._verifier(self._http.post(chemin, json=transition.model_dump(mode="json")))

    def ecrire_variante_cv(
        self, dossier: str, *, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        variante = VarianteCv(contenu=contenu, jobtitle=jobtitle, cvaccroche=cvaccroche)
        reponse = self._http.post(
            f"{_candidature(dossier)}/brouillons/cv", json=variante.model_dump(mode="json")
        )
        return self._valider(dict[str, str], reponse)["chemin"]

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        reponse = self._http.post(f"{_candidature(dossier)}/brouillons/lettre", json=dict(macros))
        return self._valider(dict[str, str], reponse)["chemin"]

    def brouillons(self, dossier: str) -> Brouillons:
        return self._valider(Brouillons, self._http.get(f"{_candidature(dossier)}/brouillons"))

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        reponse = self._http.post(f"{_candidature(dossier)}/brouillons/compilation", timeout=None)
        return self._valider(list[ResultatCompilation], reponse)

    def lettres_validees(self) -> list[LettreValidee]:
        return self._lire(list[LettreValidee], "/lettres-validees")

    def modifications_depuis(self, commit: str | None) -> Modifications:
        parametres = {} if commit is None else {"depuis": commit}
        reponse = self._http.get("/modifications", params=parametres)
        if reponse.status_code == 404:
            raise CommitInconnu(commit)
        return self._valider(Modifications, reponse)

    def _lire[T](self, schema: type[T], chemin: str) -> T:
        return self._valider(schema, self._http.get(chemin))

    @classmethod
    def _valider[T](cls, schema: type[T], reponse: httpx.Response) -> T:
        cls._verifier(reponse)
        return TypeAdapter(schema).validate_json(reponse.content)

    @staticmethod
    def _verifier(reponse: httpx.Response) -> None:
        """Relève les erreurs du service Dépôt en exceptions du port."""
        json = reponse.headers.get("content-type", "").startswith("application/json")
        corps = reponse.json() if reponse.is_error and json else {}
        match reponse.status_code, corps.get("erreur") if isinstance(corps, dict) else None:
            case 500, "fichier_invalide":
                raise DepotFileError(Path(corps["chemin"]), corps["detail"])
            case 404, "candidature_inconnue":
                raise CandidatureInconnue(corps["dossier"])
            case 409, "ecriture_refusee":
                raise EcritureRefusee(corps["detail"])
            case 503, "ecritures_bloquees":
                raise EcrituresBloquees(corps["branche_conflit"])
        reponse.raise_for_status()


def _candidature(dossier: str) -> str:
    return f"/candidatures/{quote(verifier_nom_de_dossier(dossier), safe='')}"


def client_depot(settings: Settings, transport: httpx.BaseTransport | None = None) -> ClientDepot:
    """Le client du service Dépôt de l'environnement (`DEPOT_API_URL`, `DEPOT_TIMEOUT_API`)."""
    return ClientDepot(
        httpx.Client(
            base_url=settings.depot_api_url,
            timeout=settings.depot_timeout_api,
            transport=transport,
        )
    )
