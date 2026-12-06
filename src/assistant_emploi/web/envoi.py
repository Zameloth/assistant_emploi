"""API de la vue Envoi (#63) : lien de l'Offre, Source proposée, PDF du Dossier « prête », et
« Je l'ai envoyé ». Les champs usuels, la lettre en texte et les Réponses viennent de l'API du
formulaire (#62)."""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.compilation import DocumentCompile
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.envoi import (
    DossierDEnvoi,
    JeLAiEnvoye,
    lire_envoi,
    marquer_envoyee,
    pdf_d_envoi,
)
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, STATUTS_DU_DEPOT, statut_de

router = APIRouter()


def _http(erreur: Exception) -> HTTPException:
    return HTTPException(statut_de(erreur, STATUTS_DU_DEPOT), str(erreur))


@router.get("/candidatures/{dossier}/envoi")
async def envoi(dossier: str, depot: Annotated[Depot, Depends(get_depot)]) -> DossierDEnvoi:
    """Ce qu'il faut pour soumettre le Dossier, dans l'ordre de la vue Envoi."""
    try:
        return await run_in_threadpool(lire_envoi, depot, dossier)
    except ERREURS_DU_DEPOT as erreur:
        raise _http(erreur) from erreur


@router.get(
    "/candidatures/{dossier}/envoi/pdf/{document}",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def pdf(
    dossier: str, document: DocumentCompile, depot: Annotated[Depot, Depends(get_depot)]
) -> Response:
    """Le PDF (`cv` ou `lettre`) copié dans le dossier à « prête », sous le nom envoyé, pour la
    feuille de partage du téléphone."""
    try:
        lu = await run_in_threadpool(pdf_d_envoi, depot, dossier, document)
    except ERREURS_DU_DEPOT as erreur:
        raise _http(erreur) from erreur
    if lu is None:
        raise HTTPException(404, f"le PDF ({document}) de {dossier} n'est pas dans son dossier")
    nom, contenu = lu
    return Response(
        contenu,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(nom)}"},
    )


@router.post("/candidatures/{dossier}/envoi", status_code=204)
async def je_l_ai_envoye(
    dossier: str,
    body: JeLAiEnvoye,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> None:
    """« Je l'ai envoyé » : la Candidature passe à « envoyée », datée d'aujourd'hui, avec la
    Source utilisée et la Variante CV. Refusé (409) hors de « prête »."""
    try:
        await run_in_threadpool(
            marquer_envoyee, session, depot, dossier, body.source, horloge.aujourd_hui()
        )
    except ERREURS_DU_DEPOT as erreur:
        session.rollback()
        raise _http(erreur) from erreur
    session.commit()
