"""API de l'écran de Relecture d'un Dossier de candidature (#60)."""

import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from procrastinate import App
from pydantic import BaseModel, StringConstraints
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.compilation import DocumentCompile
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.llm.ports import Notation
from assistant_emploi.redaction.dossier import lire_dossier
from assistant_emploi.redaction.formulaire import oublier_onglet
from assistant_emploi.redaction.models import DecisionSurProposition, Geste
from assistant_emploi.redaction.relecture import (
    DossierInconnu,
    MacroRetouchable,
    PreteRefusee,
    PropositionInconnue,
    PropositionRefusee,
    Relecture,
    RelectureTerminee,
    RetoucheRefusee,
    SignalementInconnu,
    TexteInvalide,
    TourRefuse,
    abandonner,
    annuler_le_tour,
    annuler_modification,
    apercu_fait_nouveau,
    confirmer_fait_nouveau,
    decider_interdit,
    decider_modification,
    decider_surcharge,
    demander_un_tour,
    enregistrer_geste,
    envoyer_les_scores,
    marquer_prete,
    relire_dans_le_depot,
    retoucher_un_texte,
    verifier_en_preparation,
)
from assistant_emploi.travaux import (
    fermer_l_onglet_sans_echec,
    mettre_en_file_regeneration_dossier,
    mettre_en_file_verification_dossier,
)
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, STATUTS_DU_DEPOT, erreur_http
from assistant_emploi.web.offres import get_job_queue
from assistant_emploi.web.pdf import REPONSE_PDF, reponse_pdf

logger = logging.getLogger(__name__)

router = APIRouter()


def get_notation(request: Request) -> Notation | None:
    return request.app.state.notation


_STATUTS: dict[type[Exception], int] = {
    DossierInconnu: 404,
    SignalementInconnu: 404,
    PreteRefusee: 409,
    PropositionInconnue: 404,
    PropositionRefusee: 409,
    RelectureTerminee: 409,
    TourRefuse: 409,
    RetoucheRefusee: 409,
    TexteInvalide: 422,
    **STATUTS_DU_DEPOT,
}


@router.get("/candidatures/{dossier}/relecture")
async def relire(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> Relecture:
    """Le Dossier tel que l'écran de Relecture le présente : PDF compilés, signalements en tête
    avec leur geste, rapport des vérifications déterministes, et ce qui refuserait « prête »."""

    try:
        return await run_in_threadpool(relire_dans_le_depot, session, depot, dossier)
    except (DossierInconnu, *ERREURS_DU_DEPOT) as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur


class GesteDemande(BaseModel):
    geste: Geste


@router.put("/candidatures/{dossier}/signalements/{affirmation_id}", status_code=204)
async def faire_un_geste(
    dossier: str,
    affirmation_id: str,
    body: GesteDemande,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> None:
    """Le geste de l'utilisateur sur un signalement : À corriger, Faux signalement ou Fait nouveau.
    Il se change tant que la Candidature est en préparation."""

    try:
        await run_in_threadpool(
            lambda: enregistrer_geste(
                session, depot, dossier, affirmation_id, body.geste, moment=horloge.maintenant()
            )
        )
    except (
        DossierInconnu,
        SignalementInconnu,
        RelectureTerminee,
        PropositionRefusee,
        *ERREURS_DU_DEPOT,
    ) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()


@router.post("/candidatures/{dossier}/prete", status_code=204)
async def prete(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    notation: Annotated[Notation | None, Depends(get_notation)],
    apres_la_reponse: BackgroundTasks,
) -> None:
    """« Marquer prête » : refusé (409, avec ses motifs) tant qu'un signalement n'a pas de geste,
    qu'une vérification déterministe échoue ou que la Passe de vérification n'est pas à jour.
    Accepté, la distance d'édition et le nombre de Tours de relecture partent en scores à
    Langfuse. L'envoi se fait une fois la session validée et la réponse rendue (tâche de fond) :
    ni transaction ouverte pendant un appel externe, ni attente de l'utilisateur sur un Langfuse
    lent, et son échec, journalisé, ne bloque pas « prête »."""
    try:
        scores = await run_in_threadpool(
            lambda: marquer_prete(
                session, depot, dossier, horloge, avec_scores=notation is not None
            )
        )
    except (DossierInconnu, PreteRefusee, *ERREURS_DU_DEPOT) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    if notation is not None and scores:
        apres_la_reponse.add_task(envoyer_les_scores, notation, dossier, scores)


@router.post("/candidatures/{dossier}/abandon", status_code=204)
async def abandon(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Abandonne la Candidature ; avant « prête », ses brouillons sont supprimés. Son onglet
    du navigateur supervisé est fermé (#118)."""

    def abandonner_et_oublier_l_onglet() -> str | None:
        abandonner(session, depot, dossier, horloge)
        return oublier_onglet(session, dossier)

    try:
        onglet = await run_in_threadpool(abandonner_et_oublier_l_onglet)
    except ERREURS_DU_DEPOT as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await fermer_l_onglet_sans_echec(job_queue, onglet)


@router.get(
    "/candidatures/{dossier}/pdf/{document}",
    response_class=Response,
    responses=REPONSE_PDF,
)
async def pdf(
    dossier: str, document: DocumentCompile, depot: Annotated[Depot, Depends(get_depot)]
) -> Response:
    """Le PDF compilé du brouillon (`cv` ou `lettre`), affiché dans l'écran de Relecture."""
    try:
        contenu = await run_in_threadpool(depot.pdf_brouillon, dossier, document)
    except ERREURS_DU_DEPOT as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur
    if contenu is None:
        raise HTTPException(404, f"le PDF ({document}) de {dossier} n'est pas compilé")
    return reponse_pdf(contenu, f"{document}.pdf")


class Decision(BaseModel):
    decision: DecisionSurProposition


async def _mettre_en_file_les_verifications(
    job_queue: App, dossier: str, autres: list[str]
) -> None:
    """La vérification du Dossier, puis celle des autres Dossiers qui partagent le fichier de
    contenu : l'écriture et son SHA sont déjà validés, une mise en file qui échoue pour un autre
    Dossier est journalisée et n'empêche pas les suivants (la Passe est déjà forcée)."""
    await mettre_en_file_verification_dossier(job_queue, dossier)
    for autre in autres:
        try:
            await mettre_en_file_verification_dossier(job_queue, autre)
        except Exception:
            logger.exception("Dossier %s : vérification non mise en file", autre)


@router.post("/candidatures/{dossier}/modifications/{modification_id}", status_code=204)
async def decider_d_une_modification(
    dossier: str,
    modification_id: int,
    body: Decision,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Accepte ou refuse une modification de fichier de contenu proposée par l'agent. Acceptée,
    elle est commitée dans le Dépôt emploi, puis le Dossier est recompilé et revérifié, comme les
    autres Dossiers en préparation qui chargent le même fichier. Une modification annulée peut
    être acceptée de nouveau (409 en Relecture hors cours), mais pas refusée."""

    try:
        autres = await run_in_threadpool(
            decider_modification, session, depot, dossier, modification_id, body.decision
        )
    except (
        RelectureTerminee,
        DossierInconnu,
        PropositionInconnue,
        PropositionRefusee,
        *ERREURS_DU_DEPOT,
    ) as e:
        session.rollback()
        raise erreur_http(e, _STATUTS) from e
    session.commit()
    if body.decision == "acceptee":
        await _mettre_en_file_les_verifications(job_queue, dossier, autres)


@router.post("/candidatures/{dossier}/modifications/{modification_id}/annulation", status_code=204)
async def annuler_une_modification(
    dossier: str,
    modification_id: int,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Annule une modification de contenu acceptée : le diff de son commit est appliqué à
    l'envers, par un nouveau commit du Dépôt emploi, puis le Dossier est recompilé et revérifié,
    comme les autres Dossiers en préparation qui chargent le même fichier. Refusée (409) hors
    Relecture en cours, sans commit gardé, ou si le fichier a changé depuis à cet endroit."""

    try:
        autres = await run_in_threadpool(
            annuler_modification, session, depot, dossier, modification_id
        )
    except (
        RelectureTerminee,
        DossierInconnu,
        PropositionInconnue,
        PropositionRefusee,
        *ERREURS_DU_DEPOT,
    ) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await _mettre_en_file_les_verifications(job_queue, dossier, autres)


@router.post("/candidatures/{dossier}/surcharges/{macro}", status_code=204)
async def decider_d_une_surcharge(
    dossier: str,
    macro: str,
    body: Decision,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Accepte ou refuse une surcharge de la lettre (`accroche`, `valeur`, `conclusion`).
    Refusée, elle est retirée de la lettre, sa valeur gardée, puis le Dossier est recompilé et
    revérifié. Acceptée après un refus, elle rétablit cette valeur dans la lettre (409 si elle
    n'est plus gardée), puis le Dossier est revérifié. Acceptée sans justification de l'agent,
    son geste la justifie : le Dossier est revérifié."""

    try:
        a_reverifier = await run_in_threadpool(
            decider_surcharge, session, depot, dossier, macro, body.decision
        )
    except (
        RelectureTerminee,
        DossierInconnu,
        PropositionInconnue,
        PropositionRefusee,
        *ERREURS_DU_DEPOT,
    ) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    if a_reverifier:
        await mettre_en_file_verification_dossier(job_queue, dossier)


@router.post("/candidatures/{dossier}/verification", status_code=202)
async def relancer_la_verification(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Remet en file les vérifications et la Passe de vérification du Dossier, sur ses
    brouillons tels qu'ils sont (après un échec de la passe, une passe périmée ou une
    vérification en échec). 409 si la Candidature n'est plus en préparation."""
    if await run_in_threadpool(lire_dossier, session, dossier) is None:
        raise HTTPException(404, f"aucun Dossier de candidature pour {dossier}")
    try:
        await run_in_threadpool(verifier_en_preparation, depot, dossier)
    except (RelectureTerminee, *ERREURS_DU_DEPOT) as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur
    await mettre_en_file_verification_dossier(job_queue, dossier)


LONGUEUR_MAX_DU_RETOUR = 4000
"""Un retour libre tient en quelques phrases ; la borne protège le prompt."""


class RetourLibre(BaseModel):
    retour: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=LONGUEUR_MAX_DU_RETOUR),
    ]


@router.post("/candidatures/{dossier}/retour", status_code=202)
async def donner_un_retour(
    dossier: str,
    body: RetourLibre,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Le retour libre de l'utilisateur sur le Dossier : un Tour de relecture, dont la régénération
    de la Variante CV et de la lettre tourne dans le worker. Un retour donné pendant une
    régénération la remplace. Refusé (409) une fois la Relecture terminée, ou avant « prêt à relire
    »."""
    try:
        demande = await run_in_threadpool(demander_un_tour, session, depot, dossier, body.retour)
    except (RelectureTerminee, DossierInconnu, TourRefuse, *ERREURS_DU_DEPOT) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    try:
        await mettre_en_file_regeneration_dossier(job_queue, dossier)
    except Exception as erreur:
        logger.exception("Dossier %s : régénération non mise en file", dossier)
        await run_in_threadpool(
            annuler_le_tour,
            session,
            dossier,
            demande,
            "la régénération n'a pas pu être mise en file",
        )
        session.commit()
        raise HTTPException(503, "file de travaux indisponible : redonner le retour") from erreur


class TexteRetouche(BaseModel):
    texte: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


@router.put("/candidatures/{dossier}/textes/{macro}", status_code=204)
async def retoucher_un_texte_du_dossier(
    dossier: str,
    macro: MacroRetouchable,
    body: TexteRetouche,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Retouche de `\\motivation` ou de `\\cvaccroche` : le brouillon est réécrit dans le
    Dépôt, puis le Dossier est recompilé et revérifié (vérifications déterministes et Passe de
    vérification sur le texte modifié). Ce n'est pas un Tour de relecture. Refusé (409) pendant
    une régénération, hors « prêt à relire » ou une fois la Relecture terminée."""
    try:
        a_reverifier = await run_in_threadpool(
            retoucher_un_texte, session, depot, dossier, macro, body.texte
        )
    except (
        RelectureTerminee,
        DossierInconnu,
        RetoucheRefusee,
        TexteInvalide,
        *ERREURS_DU_DEPOT,
    ) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    if a_reverifier:
        await mettre_en_file_verification_dossier(job_queue, dossier)


@router.post("/candidatures/{dossier}/tours/{numero}/interdit", status_code=204)
async def decider_d_un_interdit(
    dossier: str,
    numero: int,
    body: Decision,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> None:
    """Accepte ou refuse l'ajout aux interdits stylistiques proposé par l'agent au Tour de
    relecture `numero`. Accepté, il est commité dans le `CLAUDE.md` du Dépôt emploi ; refusé,
    rien n'est écrit."""
    try:
        await run_in_threadpool(decider_interdit, session, depot, dossier, numero, body.decision)
    except (PropositionInconnue, PropositionRefusee, *ERREURS_DU_DEPOT) as e:
        session.rollback()
        raise erreur_http(e, _STATUTS) from e
    session.commit()


class FaitNouveauDemande(BaseModel):
    """La Fiche projet choisie et le texte, tels que l'utilisateur les a retouchés."""

    fiche_id: str
    texte: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ApercuFaitNouveau(BaseModel):
    diff: str
    """Le diff unifié de la Fiche projet ; vide si le fait y figure déjà."""


@router.post("/candidatures/{dossier}/signalements/{affirmation_id}/fait-nouveau/apercu")
async def apercu_d_un_fait_nouveau(
    dossier: str,
    affirmation_id: str,
    body: FaitNouveauDemande,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> ApercuFaitNouveau:
    """Le diff que la confirmation du Fait nouveau ferait à la Fiche projet : rien n'est
    écrit."""
    try:
        diff = await run_in_threadpool(
            apercu_fait_nouveau, session, depot, dossier, affirmation_id, body.fiche_id, body.texte
        )
    except (PropositionInconnue, PropositionRefusee, *ERREURS_DU_DEPOT) as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur
    return ApercuFaitNouveau(diff=diff)


@router.post("/candidatures/{dossier}/signalements/{affirmation_id}/fait-nouveau", status_code=204)
async def confirmer_un_fait_nouveau(
    dossier: str,
    affirmation_id: str,
    body: FaitNouveauDemande,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> None:
    """Confirme l'ajout du Fait nouveau à la Fiche projet choisie : il est commité dans le Dépôt
    emploi, puis la Passe de vérification du Dossier est remise en file, forcée. Une seule
    confirmation par proposition (409 ensuite) ; sans confirmation, rien n'est écrit."""
    try:
        await run_in_threadpool(
            lambda: confirmer_fait_nouveau(
                session,
                depot,
                dossier,
                affirmation_id,
                body.fiche_id,
                body.texte,
                moment=horloge.maintenant(),
            )
        )
    except (PropositionInconnue, PropositionRefusee, *ERREURS_DU_DEPOT) as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_verification_dossier(job_queue, dossier)
