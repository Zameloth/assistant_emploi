"""Client HTTP de l'API interne du service Dépôt : l'adaptateur réel du port `Depot`."""

import datetime as dt
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote

import httpx
from pydantic import TypeAdapter

from assistant_emploi.config import Settings
from assistant_emploi.depot.compilation import DocumentCompile, ResultatCompilation
from assistant_emploi.depot.fichiers import (
    Attentes,
    Brouillons,
    ChoixDeComparaison,
    ChoixLus,
    ContexteRedaction,
    Coordonnees,
    DepotFileError,
    EntrepriseCible,
    Envoi,
    Evenement,
    FicheProjet,
    GoldenSet,
    JeuRedaction,
    LettreDeCandidature,
    OffreLabellisee,
    Piege,
    ReponseEnregistree,
    ReponseValidee,
    SuiviCandidature,
)
from assistant_emploi.depot.port import (
    CandidatureImportee,
    CandidatureInconnue,
    CandidaturesPassees,
    CommitInconnu,
    EcritureRefusee,
    EcrituresBloquees,
    EtatDepot,
    FaitNouveau,
    InterditStylistique,
    InversionDeModification,
    ModificationAcceptee,
    Modifications,
    NouvelleCandidature,
    PdfAJoindre,
    PiegesMarques,
    Prete,
    SourcesACompiler,
    Transition,
    VarianteCv,
    verifier_nom_de_dossier,
)
from assistant_emploi.texte import Langue

DELAI_ETAT = 2.0
"""Le délai de `/etat`, en secondes, court : `/metrics` de web l'attend, et Prometheus abandonne le
scrape entier après 10 s."""


class ClientDepot:
    """`http` pointe sur le service Dépôt (`base_url`, par exemple `http://depot:8000`)."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def etat(self) -> EtatDepot:
        return self._valider(EtatDepot, self._http.get("/etat", timeout=DELAI_ETAT))

    def attentes(self) -> Attentes:
        return self._lire(Attentes, "/attentes")

    def entreprises_cibles(self) -> list[EntrepriseCible]:
        return self._lire(list[EntrepriseCible], "/entreprises-cibles")

    def ajouter_entreprise_cible(self, entreprise: EntrepriseCible) -> bool:
        reponse = self._http.post("/entreprises-cibles", json=entreprise.model_dump(mode="json"))
        return self._valider(dict[str, bool], reponse)["ajoutee"]

    def retirer_entreprise_cible(self, ats: str, slug: str) -> bool:
        chemin = f"/entreprises-cibles/{quote(ats, safe='')}/{quote(slug, safe='')}"
        return self._valider(dict[str, bool], self._http.delete(chemin))["retiree"]

    def ajouter_interdit_stylistique(self, interdit: str) -> bool:
        corps = InterditStylistique(interdit=interdit).model_dump()
        reponse = self._http.post("/claude-md/interdits-stylistiques", json=corps)
        return self._valider(dict[str, bool], reponse)["ajoute"]

    def ajouter_fait_nouveau(self, fiche_id: str, fait: str) -> bool:
        corps = FaitNouveau(fiche_id=fiche_id, fait=fait).model_dump()
        reponse = self._http.post("/fiches-projet/faits-nouveaux", json=corps)
        return self._valider(dict[str, bool], reponse)["ajoute"]

    def coordonnees(self) -> Coordonnees:
        return self._lire(Coordonnees, "/coordonnees")

    def profil(self, langue: Langue = "fr") -> str:
        return self._lire(str, f"/profil/{langue}")

    def fiches_projet(self) -> list[FicheProjet]:
        return self._lire(list[FicheProjet], "/fiches-projet")

    def contexte_redaction(self, dossier: str) -> ContexteRedaction:
        reponse = self._http.get(f"{_candidature(dossier)}/contexte-redaction")
        return self._valider(ContexteRedaction, reponse)

    def contexte_redaction_d_offre(self, entreprise: str) -> ContexteRedaction:
        reponse = self._http.get(
            "/evaluation/redaction/contexte", params={"entreprise": entreprise}
        )
        return self._valider(ContexteRedaction, reponse)

    def compiler(self, lettre_tex: str, cv_tex: str) -> list[ResultatCompilation]:
        sources = SourcesACompiler(lettre_tex=lettre_tex, cv_tex=cv_tex)
        reponse = self._http.post("/compilation", json=sources.model_dump(), timeout=None)
        return self._valider(list[ResultatCompilation], reponse)

    def golden_set(self) -> GoldenSet:
        return self._lire(GoldenSet, "/golden-set")

    def jeu_redaction(self) -> JeuRedaction:
        return self._lire(JeuRedaction, "/evaluation/redaction")

    def choix_de_comparaison(self) -> ChoixLus:
        return self._lire(ChoixLus, "/evaluation/redaction/preferences")

    def ecrire_choix_de_comparaison(self, choix: ChoixDeComparaison) -> None:
        corps = choix.model_dump(mode="json")
        self._verifier(self._http.post("/evaluation/redaction/preferences", json=corps))

    def ecrire_offre_labellisee(self, offre: OffreLabellisee) -> None:
        self._verifier(self._http.post("/golden-set", json=offre.model_dump(mode="json")))

    def marquer_pieges(self, id_golden: str, pieges: list[Piege]) -> None:
        corps = PiegesMarques(id=id_golden, pieges=pieges).model_dump(mode="json")
        self._verifier(self._http.post("/golden-set/pieges", json=corps))

    def annonces(self) -> dict[str, str]:
        return self._lire(dict[str, str], "/candidatures/annonces")

    def suivis(self) -> dict[str, SuiviCandidature]:
        return self._lire(dict[str, SuiviCandidature], "/candidatures/suivis")

    def candidatures_passees(self) -> CandidaturesPassees:
        return self._lire(CandidaturesPassees, "/candidatures/passees")

    def suivi(self, dossier: str) -> SuiviCandidature:
        reponse = self._http.get(f"{_candidature(dossier)}/suivi")
        return self._valider(SuiviCandidature, reponse)

    def creer_candidature(self, nouvelle: NouvelleCandidature) -> str:
        reponse = self._http.post("/candidatures", json=nouvelle.model_dump(mode="json"))
        return self._valider(dict[str, str], reponse)["dossier"]

    def importer_candidatures(self, importees: list[CandidatureImportee]) -> bool:
        corps = [importee.model_dump(mode="json") for importee in importees]
        reponse = self._http.post("/candidatures/import", json=corps, timeout=None)
        return self._valider(dict[str, bool], reponse)["poussee"]

    def ajouter_evenement(self, dossier: str, evenement: Evenement) -> None:
        chemin = f"{_candidature(dossier)}/evenements"
        self._verifier(self._http.post(chemin, json=evenement.model_dump(mode="json")))

    def appliquer_transition(self, dossier: str, transition: Transition) -> None:
        chemin = f"{_candidature(dossier)}/transitions"
        self._verifier(self._http.post(chemin, json=transition.model_dump(mode="json")))

    def marquer_prete(self, dossier: str, jour: dt.date) -> None:
        prete = Prete(jour=jour)
        chemin = f"{_candidature(dossier)}/prete"
        self._verifier(self._http.post(chemin, json=prete.model_dump(mode="json")))

    def marquer_envoyee(self, dossier: str, envoi: Envoi) -> None:
        chemin = f"{_candidature(dossier)}/envoi"
        self._verifier(self._http.post(chemin, json=envoi.model_dump(mode="json")))

    def ecrire_variante_cv(
        self, dossier: str, *, langue: Langue, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        variante = VarianteCv(
            langue=langue, contenu=contenu, jobtitle=jobtitle, cvaccroche=cvaccroche
        )
        reponse = self._http.post(
            f"{_candidature(dossier)}/brouillons/cv", json=variante.model_dump(mode="json")
        )
        return self._valider(dict[str, str], reponse)["chemin"]

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        reponse = self._http.post(f"{_candidature(dossier)}/brouillons/lettre", json=dict(macros))
        return self._valider(dict[str, str], reponse)["chemin"]

    def brouillons(self, dossier: str) -> Brouillons:
        return self._valider(Brouillons, self._http.get(f"{_candidature(dossier)}/brouillons"))

    def appliquer_modification_de_contenu(
        self, dossier: str, *, fichier: str, avant: str, apres: str
    ) -> str | None:
        modification = ModificationAcceptee(fichier=fichier, avant=avant, apres=apres)
        chemin = f"{_candidature(dossier)}/modifications-de-contenu"
        reponse = self._http.post(chemin, json=modification.model_dump())
        return self._valider(dict[str, str | None], reponse)["commit"]

    def inverser_modification_de_contenu(self, dossier: str, *, fichier: str, commit: str) -> str:
        inversion = InversionDeModification(fichier=fichier, commit=commit)
        chemin = f"{_candidature(dossier)}/modifications-de-contenu/inversion"
        reponse = self._http.post(chemin, json=inversion.model_dump())
        return self._valider(dict[str, str], reponse)["commit"]

    def pdf_brouillon(self, dossier: str, document: DocumentCompile) -> bytes | None:
        return self._pdf(f"{_candidature(dossier)}/brouillons/{document}/pdf")

    def pdfs_du_dossier(self, dossier: str) -> list[PdfAJoindre]:
        return self._lire(list[PdfAJoindre], f"{_candidature(dossier)}/pdf")

    def pdf_du_dossier(self, dossier: str, document: DocumentCompile) -> bytes | None:
        return self._pdf(f"{_candidature(dossier)}/pdf/{document}")

    def _pdf(self, chemin: str) -> bytes | None:
        reponse = self._http.get(chemin)
        if reponse.status_code == 404 and _erreur(reponse) == "pdf_absent":
            return None
        self._verifier(reponse)
        return reponse.content

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        reponse = self._http.post(f"{_candidature(dossier)}/brouillons/compilation", timeout=None)
        return self._valider(list[ResultatCompilation], reponse)

    def ecrire_reponse(self, dossier: str, reponse: ReponseEnregistree) -> None:
        chemin = f"{_candidature(dossier)}/reponses"
        self._verifier(self._http.post(chemin, json=reponse.model_dump(mode="json")))

    def lettre_de_candidature(self, dossier: str) -> LettreDeCandidature | None:
        return self._lire(LettreDeCandidature | None, f"{_candidature(dossier)}/lettre")  # type: ignore[arg-type]

    def reponses_validees(self) -> list[ReponseValidee]:
        return self._lire(list[ReponseValidee], "/reponses")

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


def _erreur(reponse: httpx.Response) -> str | None:
    """Le code d'erreur d'une réponse JSON du service Dépôt, s'il y en a un."""
    if not reponse.headers.get("content-type", "").startswith("application/json"):
        return None
    corps = reponse.json()
    return corps.get("erreur") if isinstance(corps, dict) else None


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
