"""API de « Fusionner » (#153) : l'aperçu que le panneau montre, puis la fusion confirmée."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.db import get_session
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.suivi.fusion import FusionRefusee, apercevoir_la_fusion, fusionner
from assistant_emploi.suivi.models import DecisionTri
from assistant_emploi.web.offres import get_job_queue, mettre_en_file_adequation_sans_echec

router = APIRouter()


class OffreAFusionner(BaseModel):
    """Rien de son Adéquation : elle peut être à l'aveugle."""

    offre_id: int
    entreprise: str
    titre: str
    ville: str


class FusionProposee(BaseModel):
    gardee: OffreAFusionner
    absorbee: OffreAFusionner
    """Elle disparaît : ce qu'elle a passe sur l'Offre gardée."""
    decision: DecisionTri | None
    """La décision au Tri qui sera gardée ; vide s'il n'y en a aucune, ou si la fusion est
    refusée."""
    refus: str | None
    """Pourquoi ces deux Offres ne fusionnent pas ; vide si la fusion est possible."""


def _a_fusionner(offre: OffreCanonique) -> OffreAFusionner:
    return OffreAFusionner(
        offre_id=offre.id, entreprise=offre.entreprise, titre=offre.titre, ville=offre.ville
    )


@router.get("/offres/{offre_id}/fusion")
def apercu_de_la_fusion(
    offre_id: int, absorbee: int, session: Annotated[Session, Depends(get_session)]
) -> FusionProposee:
    """Les deux Offres et la décision gardée, à confirmer : `offre_id` reste, `absorbee`
    disparaît."""
    try:
        apercu = apercevoir_la_fusion(session, offre_id, absorbee)
    except OffreInconnue as erreur:
        raise HTTPException(404, "Offre inconnue") from erreur
    except ValueError as erreur:
        raise HTTPException(422, str(erreur)) from erreur
    return FusionProposee(
        gardee=_a_fusionner(apercu.gardee),
        absorbee=_a_fusionner(apercu.absorbee),
        decision=apercu.decision,
        refus=apercu.refus,
    )


class FusionDemandee(BaseModel):
    absorbee: int
    """L'Offre qui disparaît."""


class FusionFaite(BaseModel):
    offre_id: int
    """L'Offre gardée."""
    adequation_en_file: bool
    """Elle n'avait aucune Adéquation terminée : la sienne est mise en file."""


@router.post("/offres/{offre_id}/fusion")
async def fusionner_les_offres(
    offre_id: int,
    body: FusionDemandee,
    session: Annotated[Session, Depends(get_session)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> FusionFaite:
    """Fusionne l'Offre `absorbee` dans `offre_id`, en une transaction. Ne s'annule pas."""
    a_evaluer = await run_in_threadpool(_fusionner, offre_id, body.absorbee, session)
    # `reevaluer` : la fusion n'envoie aucune notification.
    en_file = a_evaluer and await mettre_en_file_adequation_sans_echec(
        job_queue, offre_id, reevaluer=True
    )
    return FusionFaite(offre_id=offre_id, adequation_en_file=en_file)


def _fusionner(offre_id: int, absorbee: int, session: Session) -> bool:
    try:
        a_evaluer = fusionner(session, offre_id, absorbee)
    except OffreInconnue as erreur:
        raise HTTPException(404, "Offre inconnue") from erreur
    except FusionRefusee as refus:
        raise HTTPException(409, str(refus)) from refus
    except ValueError as erreur:
        raise HTTPException(422, str(erreur)) from erreur
    session.commit()
    return a_evaluer
