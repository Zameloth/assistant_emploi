"""API HTTP interne du service Dépôt, pour le worker et le web (réseau du Projet seulement)."""

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from assistant_emploi.depot.compilation import DocumentCompile, ResultatCompilation
from assistant_emploi.depot.facade_mcp import application_mcp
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
)
from assistant_emploi.depot.service import ServiceDepot
from assistant_emploi.texte import Langue

logger = logging.getLogger(__name__)

SHA = re.compile(r"[0-9a-f]{7,40}")


def create_app(service: ServiceDepot) -> FastAPI:
    """L'API interne et, sur le même port, la façade MCP des agents (`/mcp`, lecture seule)."""
    mcp_app = application_mcp(service)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(title="Service Dépôt", lifespan=lifespan)

    @app.exception_handler(DepotFileError)
    def fichier_invalide(_: Request, erreur: DepotFileError) -> JSONResponse:
        logger.error("Dépôt emploi : %s", erreur)
        return JSONResponse(
            {
                "erreur": "fichier_invalide",
                "chemin": str(erreur.chemin),
                "detail": "fichier du Dépôt emploi invalide : voir les journaux du service Dépôt",
            },
            status_code=500,
        )

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        """Vivacité seulement : un conflit se lit dans `/etat` et `/metrics`, pas ici."""
        if not service.clone_valide():
            return JSONResponse({"status": "clone invalide"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @app.get("/etat")
    def etat() -> dict[str, object]:
        etat = service.etat()
        return {
            "bloque": etat.bloque,
            "branche_conflit": etat.branche_conflit,
            "commits_en_attente": etat.commits_en_attente,
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        etat = service.etat()
        return (
            "# HELP depot_ecritures_bloquees 1 si un conflit au rebase bloque les écritures.\n"
            "# TYPE depot_ecritures_bloquees gauge\n"
            f"depot_ecritures_bloquees {int(etat.bloque)}\n"
            "# HELP depot_commits_en_attente Commits locaux pas encore poussés.\n"
            "# TYPE depot_commits_en_attente gauge\n"
            f"depot_commits_en_attente {etat.commits_en_attente}\n"
        )

    @app.get("/attentes")
    def attentes() -> Attentes:
        return service.attentes()

    @app.get("/entreprises-cibles")
    def entreprises_cibles() -> list[EntrepriseCible]:
        return service.entreprises_cibles()

    @app.post("/entreprises-cibles")
    def ajouter_entreprise_cible(entreprise: EntrepriseCible) -> dict[str, bool]:
        return {"ajoutee": service.ajouter_entreprise_cible(entreprise)}

    @app.delete("/entreprises-cibles/{ats}/{slug}")
    def retirer_entreprise_cible(ats: str, slug: str) -> dict[str, bool]:
        return {"retiree": service.retirer_entreprise_cible(ats, slug)}

    @app.post("/claude-md/interdits-stylistiques")
    def ajouter_interdit_stylistique(corps: InterditStylistique) -> dict[str, bool]:
        return {"ajoute": service.ajouter_interdit_stylistique(corps.interdit)}

    @app.post("/fiches-projet/faits-nouveaux")
    def ajouter_fait_nouveau(corps: FaitNouveau) -> dict[str, bool]:
        return {"ajoute": service.ajouter_fait_nouveau(corps.fiche_id, corps.fait)}

    @app.get("/coordonnees")
    def coordonnees() -> Coordonnees:
        return service.coordonnees()

    @app.get("/profil/{langue}")
    def profil(langue: Langue) -> str:
        return service.profil(langue)

    @app.get("/fiches-projet")
    def fiches_projet() -> list[FicheProjet]:
        return service.fiches_projet()

    @app.get("/golden-set")
    def golden_set() -> GoldenSet:
        return service.golden_set()

    @app.get("/evaluation/redaction")
    def jeu_redaction() -> JeuRedaction:
        return service.jeu_redaction()

    @app.get("/evaluation/redaction/contexte")
    def contexte_redaction_d_offre(entreprise: str) -> ContexteRedaction:
        return service.contexte_redaction_d_offre(entreprise)

    @app.get("/evaluation/redaction/preferences")
    def choix_de_comparaison() -> ChoixLus:
        return service.choix_de_comparaison()

    @app.post("/evaluation/redaction/preferences", status_code=204)
    def ecrire_choix_de_comparaison(choix: ChoixDeComparaison) -> None:
        service.ecrire_choix_de_comparaison(choix)

    @app.post("/golden-set", status_code=204)
    def ecrire_offre_labellisee(offre: OffreLabellisee) -> None:
        service.ecrire_offre_labellisee(offre)

    @app.post("/golden-set/pieges", status_code=204)
    def marquer_pieges(marques: PiegesMarques) -> None:
        service.marquer_pieges(marques.id, marques.pieges)

    @app.get("/candidatures/annonces")
    def annonces() -> dict[str, str]:
        return service.annonces()

    @app.get("/candidatures/passees")
    def candidatures_passees() -> CandidaturesPassees:
        return service.candidatures_passees()

    @app.get("/candidatures/suivis")
    def suivis() -> dict[str, SuiviCandidature]:
        return service.suivis()

    @app.exception_handler(CandidatureInconnue)
    def candidature_inconnue(_: Request, erreur: CandidatureInconnue) -> JSONResponse:
        return JSONResponse(
            {"erreur": "candidature_inconnue", "dossier": str(erreur)}, status_code=404
        )

    @app.exception_handler(EcritureRefusee)
    def ecriture_refusee(_: Request, erreur: EcritureRefusee) -> JSONResponse:
        return JSONResponse({"erreur": "ecriture_refusee", "detail": str(erreur)}, status_code=409)

    @app.exception_handler(EcrituresBloquees)
    def ecritures_bloquees(_: Request, erreur: EcrituresBloquees) -> JSONResponse:
        return JSONResponse(
            {"erreur": "ecritures_bloquees", "branche_conflit": str(erreur)}, status_code=503
        )

    @app.get("/candidatures/{dossier}/suivi")
    def suivi(dossier: str) -> SuiviCandidature:
        return service.suivi(dossier)

    @app.post("/candidatures", status_code=201)
    def creer_candidature(nouvelle: NouvelleCandidature) -> dict[str, str]:
        return {"dossier": service.creer_candidature(nouvelle)}

    @app.post("/candidatures/import")
    def importer_candidatures(importees: list[CandidatureImportee]) -> dict[str, bool]:
        return {"poussee": service.importer_candidatures(importees)}

    @app.post("/candidatures/{dossier}/evenements", status_code=204)
    def ajouter_evenement(dossier: str, evenement: Evenement) -> None:
        service.ajouter_evenement(dossier, evenement)

    @app.post("/candidatures/{dossier}/transitions", status_code=204)
    def appliquer_transition(dossier: str, transition: Transition) -> None:
        service.appliquer_transition(dossier, transition)

    @app.post("/candidatures/{dossier}/prete", status_code=204)
    def marquer_prete(dossier: str, prete: Prete) -> None:
        service.marquer_prete(dossier, prete.jour)

    @app.post("/candidatures/{dossier}/envoi", status_code=204)
    def marquer_envoyee(dossier: str, envoi: Envoi) -> None:
        service.marquer_envoyee(dossier, envoi)

    @app.post("/candidatures/{dossier}/modifications-de-contenu")
    def appliquer_modification_de_contenu(
        dossier: str, modification: ModificationAcceptee
    ) -> dict[str, str | None]:
        commit = service.appliquer_modification_de_contenu(dossier, **modification.model_dump())
        return {"commit": commit}

    @app.post("/candidatures/{dossier}/modifications-de-contenu/inversion")
    def inverser_modification_de_contenu(
        dossier: str, inversion: InversionDeModification
    ) -> dict[str, str]:
        commit = service.inverser_modification_de_contenu(dossier, **inversion.model_dump())
        return {"commit": commit}

    @app.post("/candidatures/{dossier}/brouillons/cv")
    def ecrire_variante_cv(dossier: str, variante: VarianteCv) -> dict[str, str]:
        return {"chemin": service.ecrire_variante_cv(dossier, **variante.model_dump())}

    @app.post("/candidatures/{dossier}/brouillons/lettre")
    def ecrire_lettre(dossier: str, macros: dict[str, str]) -> dict[str, str]:
        return {"chemin": service.ecrire_lettre(dossier, macros=macros)}

    @app.post("/compilation")
    def compiler(sources: SourcesACompiler) -> list[ResultatCompilation]:
        return service.compiler(sources.lettre_tex, sources.cv_tex)

    @app.post("/candidatures/{dossier}/brouillons/compilation")
    def compiler_brouillons(dossier: str) -> list[ResultatCompilation]:
        return service.compiler_brouillons(dossier)

    @app.get("/candidatures/{dossier}/brouillons/{document}/pdf")
    def pdf_brouillon(dossier: str, document: DocumentCompile) -> Response:
        pdf = service.pdf_brouillon(dossier, document)
        if pdf is None:
            return JSONResponse({"erreur": "pdf_absent"}, status_code=404)
        return Response(pdf, media_type="application/pdf")

    @app.get("/candidatures/{dossier}/pdf")
    def pdfs_du_dossier(dossier: str) -> list[PdfAJoindre]:
        return service.pdfs_du_dossier(dossier)

    @app.get("/candidatures/{dossier}/pdf/{document}")
    def pdf_du_dossier(dossier: str, document: DocumentCompile) -> Response:
        pdf = service.pdf_du_dossier(dossier, document)
        if pdf is None:
            return JSONResponse({"erreur": "pdf_absent"}, status_code=404)
        return Response(pdf, media_type="application/pdf")

    @app.get("/candidatures/{dossier}/contexte-redaction")
    def contexte_redaction(dossier: str) -> ContexteRedaction:
        return service.contexte_redaction(dossier)

    @app.get("/candidatures/{dossier}/brouillons")
    def brouillons(dossier: str) -> Brouillons:
        return service.brouillons(dossier)

    @app.get("/candidatures/{dossier}/lettre")
    def lettre_de_candidature(dossier: str) -> LettreDeCandidature | None:
        return service.lettre_de_candidature(dossier)

    @app.post("/candidatures/{dossier}/reponses", status_code=204)
    def ecrire_reponse(dossier: str, reponse: ReponseEnregistree) -> None:
        service.ecrire_reponse(dossier, reponse)

    @app.get("/reponses")
    def reponses_validees() -> list[ReponseValidee]:
        return service.reponses_validees()

    @app.get("/modifications")
    def modifications(depuis: str | None = None) -> Modifications:
        if depuis is not None and not SHA.fullmatch(depuis):
            raise HTTPException(400, "depuis : SHA hexadécimal de 7 à 40 caractères attendu")
        try:
            return service.modifications_depuis(depuis)
        except CommitInconnu as erreur:
            raise HTTPException(404, f"commit inconnu : {depuis}") from erreur

    app.router.routes.extend(mcp_app.routes)  # la seule route `/mcp`, sans monter tout le reste
    return app
