"""API de la vue Envoi (#63) : lien de l'Offre, PDF du Dossier « prête », champs usuels, lettre
en texte, Source suggérée, et « Je l'ai envoyé ». Les Questions et Réponses viennent de l'API du
formulaire (#62)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from procrastinate import App
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.compilation import DocumentCompile
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.redaction.formulaire import onglet_de_la_candidature, oublier_onglet
from assistant_emploi.suivi.envoi import JeLAiEnvoye, VueEnvoi, lire_envoi, marquer_envoyee
from assistant_emploi.travaux import fermer_l_onglet_sans_echec, mettre_en_file_ouverture_offre
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, erreur_http
from assistant_emploi.web.offres import get_job_queue
from assistant_emploi.web.pdf import REPONSE_PDF, reponse_pdf

router = APIRouter()


@router.get("/candidatures/{dossier}/envoi")
async def envoi(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> VueEnvoi:
    """Ce qu'il faut pour soumettre le Dossier, dans l'ordre de la vue Envoi."""
    try:
        return await run_in_threadpool(lire_envoi, session, depot, dossier)
    except ERREURS_DU_DEPOT as erreur:
        raise erreur_http(erreur) from erreur


@router.get(
    "/candidatures/{dossier}/envoi/pdf/{document}",
    response_class=Response,
    responses=REPONSE_PDF,
)
async def pdf(
    dossier: str, document: DocumentCompile, depot: Annotated[Depot, Depends(get_depot)]
) -> Response:
    """Le PDF (`cv` ou `lettre`) copié dans le dossier à « prête », sous son nom de fichier,
    pour la feuille de partage du téléphone."""

    def lire() -> tuple[str, bytes | None] | None:
        nom = next((p.nom for p in depot.pdfs_du_dossier(dossier) if p.document == document), None)
        return (nom, depot.pdf_du_dossier(dossier, document)) if nom else None

    try:
        lu = await run_in_threadpool(lire)
    except ERREURS_DU_DEPOT as erreur:
        raise erreur_http(erreur) from erreur
    if lu is None or lu[1] is None:
        raise HTTPException(404, f"le PDF ({document}) de {dossier} n'est pas dans son dossier")
    return reponse_pdf(lu[1], lu[0])


@router.post("/candidatures/{dossier}/envoi/navigateur", status_code=202)
async def ouvrir_dans_le_navigateur_supervise(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """« Ouvrir l'Offre dans le navigateur supervisé » (#64) : met l'ordre dans la file du
    `pilote`, qui l'ouvre dans un nouvel onglet de Neko, l'onglet de la Candidature (#118), ou
    remet celui-ci devant s'il est encore ouvert. Refusé (409) sans lien de l'Offre."""
    try:
        suivi = await run_in_threadpool(depot.suivi, dossier)
    except ERREURS_DU_DEPOT as erreur:
        raise erreur_http(erreur) from erreur
    if not suivi.offre.url:
        raise HTTPException(409, f"l'Offre de {dossier} n'a pas de lien à ouvrir")
    onglet = await run_in_threadpool(onglet_de_la_candidature, session, dossier)
    await mettre_en_file_ouverture_offre(job_queue, dossier, str(suivi.offre.url), onglet)


@router.post("/candidatures/{dossier}/envoi", status_code=204)
async def je_l_ai_envoye(
    dossier: str,
    body: JeLAiEnvoye,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """« Je l'ai envoyé » : la Candidature passe à « envoyée », datée d'aujourd'hui, avec la
    Source utilisée et la Variante CV, et son onglet est fermé. Refusé (409) hors de
    « prête »."""

    def envoyer() -> str | None:
        marquer_envoyee(session, depot, dossier, body.source, horloge.aujourd_hui())
        return oublier_onglet(session, dossier)

    try:
        onglet = await run_in_threadpool(envoyer)
    except ERREURS_DU_DEPOT as erreur:
        session.rollback()
        raise erreur_http(erreur) from erreur
    session.commit()
    await fermer_l_onglet_sans_echec(job_queue, onglet)
