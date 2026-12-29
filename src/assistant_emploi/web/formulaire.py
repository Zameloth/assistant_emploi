"""API du formulaire de candidature (#62) : champs usuels, prétentions, lettre en texte, et les
Questions de formulaire avec leurs Réponses. Reprise par la vue Envoi (#63) et par la lecture
des Questions dans le DOM (#65)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.navigateur.pre_remplissage import (
    AtsInconnu,
    Consigne,
    PreRemplissageRefuse,
)
from assistant_emploi.redaction.formulaire import (
    CadreARemplir,
    CadreAvecFichiers,
    CadreRempli,
    DossierInconnu,
    EtatDuPreRemplissage,
    Formulaire,
    FormulaireClos,
    GesteSurReponse,
    LecturePage,
    LettreLongueDemandee,
    LimiteModifiee,
    NouvelleQuestion,
    PageDeLExtension,
    PlanDesFichiers,
    PretentionsModifiees,
    QuestionEnDouble,
    QuestionInconnue,
    QuestionLue,
    RegenerationDemandee,
    ReponseRefusee,
    ReponseRetouchee,
    ajouter_question,
    demander_lecture_page,
    demander_lettre_longue,
    demander_pre_remplissage,
    enregistrer_geste_sur_reponse,
    lire_formulaire,
    modifier_limite,
    modifier_pretentions,
    noter_bilan_de_l_extension,
    onglet_de_la_candidature,
    plan_des_fichiers,
    plan_des_textes,
    regenerer,
    retirer_question,
    retoucher_reponse,
    valider_reponse,
)
from assistant_emploi.redaction.relecture import SignalementInconnu
from assistant_emploi.travaux import (
    mettre_en_file_lecture_page,
    mettre_en_file_pre_remplissage,
    mettre_en_file_questions_page,
    mettre_en_file_reponse,
)
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, STATUTS_DU_DEPOT, erreur_http
from assistant_emploi.web.offres import get_job_queue

router = APIRouter()

_STATUTS: dict[type[Exception], int] = {
    DossierInconnu: 404,
    QuestionInconnue: 404,
    QuestionEnDouble: 409,
    SignalementInconnu: 404,
    FormulaireClos: 409,
    ReponseRefusee: 409,
    PreRemplissageRefuse: 409,
    AtsInconnu: 409,
    **STATUTS_DU_DEPOT,
}
_ERREURS = (
    DossierInconnu,
    QuestionInconnue,
    QuestionEnDouble,
    SignalementInconnu,
    FormulaireClos,
    ReponseRefusee,
    PreRemplissageRefuse,
    AtsInconnu,
    *ERREURS_DU_DEPOT,
)


@router.get("/candidatures/{dossier}/formulaire")
async def formulaire(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> Formulaire:
    """Ce qu'il faut pour remplir le formulaire de l'Offre : champs usuels, prétentions
    proposées (ou retenues par l'utilisateur), lettre en texte, Questions et Réponses."""
    try:
        return await run_in_threadpool(lire_formulaire, session, depot, dossier)
    except _ERREURS as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur


@router.post("/candidatures/{dossier}/questions", status_code=201)
async def ajouter(
    dossier: str,
    body: NouvelleQuestion,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> QuestionLue:
    """Ajoute une Question de formulaire collée par l'utilisateur, avec la limite de caractères du
    champ, et met la génération de sa Réponse en file. Refusé (409) après l'Issue."""
    try:
        question = await run_in_threadpool(
            lambda: ajouter_question(session, depot, dossier, body, moment=horloge.maintenant())
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_reponse(job_queue, question.id)
    return question


@router.post("/candidatures/{dossier}/questions/lecture", status_code=202)
async def lire_cette_page(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> LecturePage:
    """« Lire cette page » (#65) : le `pilote` lira les Questions de formulaire de l'onglet
    de la Candidature (#118), ou à défaut de l'onglet actif, du navigateur supervisé, sans y
    cliquer ni rien y saisir, et le worker les ajoutera au formulaire ; `lecture_page` du
    formulaire en suit l'état. Refusé (409) après l'Issue."""

    def demander() -> tuple[LecturePage, str | None]:
        lecture = demander_lecture_page(session, depot, dossier, moment=horloge.maintenant())
        return lecture, onglet_de_la_candidature(session, dossier)

    try:
        lecture, onglet = await run_in_threadpool(demander)
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_lecture_page(job_queue, dossier, onglet)
    return lecture


@router.post("/candidatures/{dossier}/questions/page", status_code=202)
async def recevoir_une_page_lue(
    dossier: str,
    body: PageDeLExtension,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> LecturePage:
    """« Lire cette page » par l'extension (#126) : la page est déjà lue, le worker en tire les
    Questions de formulaire, comme de celle du `pilote`. Refusé (409) après l'Issue."""
    try:
        lecture = await run_in_threadpool(
            lambda: demander_lecture_page(session, depot, dossier, moment=horloge.maintenant())
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_questions_page(
        job_queue,
        dossier,
        page=body.page.model_dump(mode="json"),
        repli=body.repli,
        cadres_ignores=body.cadres_ignores,
    )
    return lecture


@router.post("/candidatures/{dossier}/pre-remplissage", status_code=202)
async def pre_remplir(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> EtatDuPreRemplissage:
    """« Pré-remplir » (#95) : le `pilote` remplira le formulaire de l'onglet de la
    Candidature, ou à défaut de l'onglet actif, avec les champs usuels, les Prétentions, les
    Réponses et les PDF du Dossier, sans jamais le soumettre ; l'utilisateur relit et soumet
    lui-même. `pre_remplissage` du formulaire en suit l'état, champ par champ. Refusé (409) après
    l'Issue ; le pilote refuse LinkedIn, Indeed et HelloWork."""

    def demander():
        etat, valeurs = demander_pre_remplissage(
            session, depot, dossier, moment=horloge.maintenant()
        )
        return etat, valeurs, onglet_de_la_candidature(session, dossier)

    try:
        etat, valeurs, onglet = await run_in_threadpool(demander)
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_pre_remplissage(
        job_queue, dossier, valeurs.model_dump(mode="json"), onglet
    )
    return etat


@router.post("/candidatures/{dossier}/pre-remplissage/fichiers")
async def fichiers_pour_l_extension(
    dossier: str,
    body: CadreARemplir,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> PlanDesFichiers:
    """« Pré-remplir » par l'extension (#127), première étape : les PDF à joindre, d'après les
    champs qu'elle a inventoriés. Refusé (409) après l'Issue, sur LinkedIn, Indeed et HelloWork,
    et pour un ATS inconnu."""
    try:
        return await run_in_threadpool(plan_des_fichiers, session, depot, dossier, body)
    except _ERREURS as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur


@router.post("/candidatures/{dossier}/pre-remplissage/consignes")
async def consignes_pour_l_extension(
    dossier: str,
    body: CadreAvecFichiers,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> list[Consigne]:
    """Deuxième étape : les textes à saisir, une fois les PDF joints."""
    try:
        return await run_in_threadpool(plan_des_textes, session, depot, dossier, body)
    except _ERREURS as erreur:
        raise erreur_http(erreur, _STATUTS) from erreur


@router.post("/candidatures/{dossier}/pre-remplissage/bilan")
async def bilan_de_l_extension(
    dossier: str,
    body: CadreRempli,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> EtatDuPreRemplissage:
    """Dernière étape : l'état de chaque champ, noté dans `pre_remplissage` du formulaire comme
    après le `pilote`, et que l'extension montre dans la page."""
    try:
        etat = await run_in_threadpool(
            lambda: noter_bilan_de_l_extension(session, dossier, body, moment=horloge.maintenant())
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    return etat


@router.put("/candidatures/{dossier}/pretentions", status_code=204)
async def retenir_des_pretentions(
    dossier: str,
    body: PretentionsModifiees,
    session: Annotated[Session, Depends(get_session)],
) -> None:
    """Retient les prétentions de l'utilisateur à la place de la proposition ; `null` y revient."""
    try:
        await run_in_threadpool(modifier_pretentions, session, dossier, body.montant)
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()


@router.put("/candidatures/{dossier}/questions/{question_id}/reponse")
async def retoucher(
    dossier: str,
    question_id: int,
    body: ReponseRetouchee,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> QuestionLue:
    """Remplace le texte de la Réponse par celui que l'utilisateur a retouché, et met en file ses
    vérifications : il n'est validable qu'une fois vérifié. Refusé (409) au-delà de la limite,
    pendant une rédaction ou après l'Issue."""
    try:
        question = await run_in_threadpool(
            retoucher_reponse, session, depot, dossier, question_id, body.reponse
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_reponse(job_queue, question_id)
    return question


@router.put(
    "/candidatures/{dossier}/questions/{question_id}/signalements/{affirmation_id}",
    status_code=204,
)
async def geste_sur_reponse(
    dossier: str,
    question_id: int,
    affirmation_id: str,
    body: GesteSurReponse,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> None:
    """Le geste de l'utilisateur sur un signalement de la Réponse (À corriger, Faux signalement,
    Fait nouveau), comme en Relecture."""
    try:
        await run_in_threadpool(
            lambda: enregistrer_geste_sur_reponse(
                session,
                depot,
                dossier,
                question_id,
                affirmation_id,
                body.geste,
                moment=horloge.maintenant(),
            )
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()


@router.post("/candidatures/{dossier}/questions/{question_id}/validation")
async def valider(
    dossier: str,
    question_id: int,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> QuestionLue:
    """Valide la Réponse telle qu'elle a été vérifiée : elle est commitée dans `reponses.md`
    de la Candidature. Refusé (409) avec ses motifs : pas encore vérifiée, vérification
    déterministe en échec, Passe absente, signalement sans geste, ou après l'Issue."""
    try:
        question = await run_in_threadpool(
            lambda: valider_reponse(
                session,
                depot,
                dossier,
                question_id,
                moment=horloge.maintenant(),
                jour=horloge.aujourd_hui(),
            )
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    return question


@router.post("/candidatures/{dossier}/lettre-longue", status_code=201)
async def lettre_longue(
    dossier: str,
    body: LettreLongueDemandee,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> QuestionLue:
    """Demande la lettre longue, générée comme une Réponse, avec la limite du champ s'il y en
    a une."""
    try:
        question = await run_in_threadpool(
            lambda: demander_lettre_longue(
                session, depot, dossier, body.limite, moment=horloge.maintenant()
            )
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_reponse(job_queue, question.id)
    return question


@router.post("/candidatures/{dossier}/questions/{question_id}/generation", status_code=202)
async def regenerer_la_reponse(
    dossier: str,
    question_id: int,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
    body: RegenerationDemandee | None = None,
) -> None:
    """Remet en file la génération de la Réponse (après un échec, pour une autre, ou si elle
    semble bloquée), avec le retour libre de l'utilisateur s'il en donne un."""
    retour = body.retour if body else None
    try:
        await run_in_threadpool(regenerer, session, depot, dossier, question_id, retour)
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_reponse(job_queue, question_id)


@router.patch("/candidatures/{dossier}/questions/{question_id}")
async def corriger_la_limite(
    dossier: str,
    question_id: int,
    body: LimiteModifiee,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> QuestionLue:
    """Corrige la limite de caractères du champ et remet la Réponse en génération."""
    try:
        question = await run_in_threadpool(
            modifier_limite, session, depot, dossier, question_id, body.limite
        )
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
    await mettre_en_file_reponse(job_queue, question_id)
    return question


@router.delete("/candidatures/{dossier}/questions/{question_id}", status_code=204)
async def retirer(
    dossier: str,
    question_id: int,
    session: Annotated[Session, Depends(get_session)],
) -> None:
    """Retire la Question du formulaire ; une Réponse validée reste dans `reponses.md`."""
    try:
        await run_in_threadpool(retirer_question, session, dossier, question_id)
    except _ERREURS as erreur:
        session.rollback()
        raise erreur_http(erreur, _STATUTS) from erreur
    session.commit()
