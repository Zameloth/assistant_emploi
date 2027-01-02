"""Ce que web et worker partagent de la file de travaux : le nom des travaux et la connexion."""

import asyncio
import logging
from collections.abc import Callable, Sequence

from procrastinate import App, PsycopgConnector
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy.engine import make_url

logger = logging.getLogger(__name__)

NOM_TRAVAIL_DEMO = "demo.saluer"
NOM_TRAVAIL_ADEQUATION = "adequation.evaluer"
"""Évalue une Offre canonique (Pré-tri puis Adéquation complète) ; argument : `offre_id`."""
NOM_TRAVAIL_ALERTE_IMMEDIATE = "notifications.alerte_immediate"
"""Envoie l'Alerte immédiate d'une Offre dont l'Adéquation est complète ; argument : `offre_id`."""
NOM_TRAVAIL_GENERATION_DOSSIER = "redaction.generer_dossier"
"""Génère le Dossier de candidature d'une Candidature ; argument : `dossier`."""
NOM_TRAVAIL_VERIFICATION_DOSSIER = "redaction.verifier_dossier"
"""Relance les vérifications et la Passe de vérification d'un Dossier édité ; argument :
`dossier`."""
NOM_TRAVAIL_REGENERATION_DOSSIER = "redaction.regenerer_dossier"
"""Régénère le Dossier de candidature après un retour libre de l'utilisateur (Tour de relecture) ;
argument : `dossier`."""
NOM_TRAVAIL_REPONSE = "redaction.repondre"
"""Génère et vérifie la Réponse à une Question de formulaire ; argument : `question_id`."""
NOM_TRAVAIL_CHOIX_DU_PROFIL = "redaction.proposer_un_choix"
"""Cherche dans le Profil le Choix proposé d'une Question à choix (#131) ; argument :
`question_id`."""
NOM_TRAVAIL_PRECHARGEMENT_QUESTIONS = "redaction.precharger_questions"
"""Pré-charge les Questions de formulaire publiées par l'ATS de l'Offre ; argument : `dossier`."""
NOM_TRAVAIL_OUVRIR_OFFRE = "navigateur.ouvrir_offre"
"""Ouvre l'Offre dans un nouvel onglet du navigateur supervisé et le passe au worker comme
l'onglet de la Candidature (#118), ou remet devant celui-ci s'il est encore ouvert ;
arguments : `url`, `dossier`, `onglet`. Pour le `pilote` seul, dans
la file `navigateur`."""
NOM_TRAVAIL_LIRE_PAGE = "navigateur.lire_page"
"""« Lire cette page » : lit les champs de formulaire de l'onglet de la Candidature (à défaut,
de l'onglet actif) du navigateur supervisé et les passe au worker ; arguments : `dossier`,
`onglet`. Pour le `pilote` seul, dans la file `navigateur`."""
NOM_TRAVAIL_FERMER_ONGLET = "navigateur.fermer_onglet"
"""Ferme l'onglet qu'avait ouvert le `pilote` pour une Candidature envoyée ou abandonnée
(#118) ; argument : `onglet`. Pour le `pilote` seul, dans la file `navigateur`."""
NOM_TRAVAIL_QUESTIONS_PAGE = "redaction.questions_de_la_page"
"""Tire les Questions de formulaire de la page lue par le `pilote` et les ajoute à la
Candidature ; arguments : `dossier`, puis `page` (la `PageLue` en JSON) ou `erreur`, et
`repli` si c'est l'onglet actif qui a été lu et `cadres_ignores`. La page vient du `pilote`, ou de
l'extension par l'API (#126)."""
NOM_TRAVAIL_ONGLET_OUVERT = "redaction.onglet_ouvert"
"""Retient l'onglet que le `pilote` a ouvert pour la Candidature (#118) ; arguments :
`dossier`, `onglet`."""
NOM_TRAVAIL_PRE_REMPLIR = "navigateur.pre_remplir"
"""« Pré-remplir » (#95) : remplit le formulaire de l'onglet de la Candidature (à défaut, de
l'onglet actif) avec les valeurs du Dossier, sans le soumettre, et passe l'état des champs au
worker ; arguments : `dossier`, `valeurs` (les `ValeursDuDossier` en JSON), `onglet`. Pour le
`pilote` seul, dans la file `navigateur`."""
NOM_TRAVAIL_PRE_REMPLISSAGE_FAIT = "redaction.pre_remplissage_fait"
"""Enregistre ce que le `pilote` a pré-rempli ; arguments : `dossier`, puis `resultat` (le
`PreRemplissage` en JSON) ou `erreur`, et `repli` si c'est l'onglet actif qui a été rempli."""
FILE_NAVIGATEUR = "navigateur"
"""La file des ordres du `pilote`. Le worker ne la lit jamais : il ne joint pas le CDP."""
FILE_PAR_DEFAUT = "default"
"""La file de tous les autres travaux du worker, qui les prend un par un."""
FILE_INTERACTIF = "interactif"
"""La file des travaux courts que l'utilisateur attend devant l'écran (le tri des Questions de la
page lue, les Choix proposés tirés du Profil). Le worker la lit dans une seconde boucle : un long
travail de la file `default` (une génération de Dossier, une Relève) ne la retarde pas."""
NOM_TRAVAIL_LECTURE_ALERTES = "collecte.lecture_alertes"
"""Lit les emails d'alerte en attente de lecture ; sans argument."""


def connector_depuis_url(database_url: str) -> PsycopgConnector:
    conninfo = make_url(database_url).set(drivername="postgresql")
    return PsycopgConnector(conninfo=conninfo.render_as_string(hide_password=False))


async def mettre_en_file_adequation(
    job_queue: App, offre_id: int, *, reevaluer: bool = False
) -> int | None:
    """Met en file l'Adéquation d'une Offre ; renvoie l'identifiant du travail, ou `None` si
    elle y attend déjà. Avec `reevaluer` (le rattrapage du texte des Offres LinkedIn, #105), une
    nouvelle Adéquation est enregistrée à côté de l'ancienne, sans notification.

    Le `queueing_lock` refuse un second travail en attente pour la même Offre, le `lock`
    empêche deux workers de l'évaluer en même temps : l'Offre n'est pas payée deux fois. Le
    travail lui-même est idempotent (une Offre déjà évaluée garde son Adéquation).
    """
    verrou = f"adequation:{offre_id}"
    tache = job_queue.configure_task(name=NOM_TRAVAIL_ADEQUATION, queueing_lock=verrou, lock=verrou)
    try:
        if reevaluer:
            return await tache.defer_async(offre_id=offre_id, reevaluer=True)
        return await tache.defer_async(offre_id=offre_id)
    except AlreadyEnqueued:
        return None


def adequations_depuis_un_fil(job_queue: App) -> Callable[[list[int]], None]:
    """Pour un travail qui s'exécute dans un fil (`asyncio.to_thread`) : une fonction qui met en
    file l'Adéquation de chaque Offre par la boucle d'événements de l'appelant, et attend que ce
    soit fait. À créer dans la boucle, avant de passer au fil."""
    boucle = asyncio.get_running_loop()

    def mettre_en_file(offres: list[int]) -> None:
        for offre_id in offres:
            asyncio.run_coroutine_threadsafe(
                mettre_en_file_adequation(job_queue, offre_id), boucle
            ).result()

    return mettre_en_file


async def mettre_en_file_alerte_immediate(job_queue: App, offre_id: int) -> int | None:
    """Met en file l'Alerte immédiate d'une Offre ; `None` si elle y attend déjà. Le travail
    n'évalue rien : il ne fait que notifier, et se réessaie sans refaire l'Adéquation."""
    verrou = f"alerte:{offre_id}"
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_ALERTE_IMMEDIATE, queueing_lock=verrou, lock=verrou
    )
    try:
        return await tache.defer_async(offre_id=offre_id)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_generation_dossier(job_queue: App, dossier: str) -> int | None:
    """Met en file la génération du Dossier de candidature ; renvoie l'identifiant du travail,
    ou `None` s'il y attend déjà. Un seul travail en attente et un seul en cours par
    Candidature : le Dossier n'est pas rédigé (ni payé) deux fois en même temps."""
    verrou = f"dossier:{dossier}"
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_GENERATION_DOSSIER, queueing_lock=verrou, lock=verrou
    )
    try:
        return await tache.defer_async(dossier=dossier)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_verification_dossier(job_queue: App, dossier: str) -> int | None:
    """Met en file la vérification d'un Dossier après une édition directe ; renvoie
    l'identifiant du travail, ou `None` s'il y attend déjà : des éditions rapprochées ne
    donnent qu'une vérification, qui lit les brouillons au moment où elle tourne. Elle partage
    le verrou de la génération : jamais pendant que le Dossier est rédigé.

    Appelée par le worker après un échec de la passe ; l'édition directe (#61) et l'écran de
    Relecture (#60) la brancheront."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_VERIFICATION_DOSSIER,
        queueing_lock=f"verification:{dossier}",
        lock=f"dossier:{dossier}",
    )
    try:
        return await tache.defer_async(dossier=dossier)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_regeneration_dossier(job_queue: App, dossier: str) -> int | None:
    """Met en file la régénération d'un Tour de relecture ; `None` si elle y attend déjà : elle
    lira le dernier retour quand elle tournera. Elle partage le verrou de la génération et de
    la vérification : une seule rédaction du Dossier à la fois, donc deux régénérations ne
    mélangent jamais leurs brouillons."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_REGENERATION_DOSSIER,
        queueing_lock=f"regeneration:{dossier}",
        lock=f"dossier:{dossier}",
    )
    try:
        return await tache.defer_async(dossier=dossier)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_reponse(job_queue: App, question_id: int) -> int | None:
    """Met en file la génération de la Réponse à une Question ; `None` si elle y attend déjà.
    Une seule génération à la fois par Question : la Réponse n'est pas payée deux fois."""
    verrou = f"reponse:{question_id}"
    tache = job_queue.configure_task(name=NOM_TRAVAIL_REPONSE, queueing_lock=verrou, lock=verrou)
    try:
        return await tache.defer_async(question_id=question_id)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_choix_du_profil(job_queue: App, question_id: int) -> int | None:
    """Met en file (`interactif`) la recherche du Choix proposé d'une Question à choix dans le
    Profil ; `None` si elle y attend déjà. Une seule à la fois par Question : elle n'est pas payée
    deux fois."""
    verrou = f"choix:{question_id}"
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_CHOIX_DU_PROFIL,
        queue=FILE_INTERACTIF,
        queueing_lock=verrou,
        lock=verrou,
    )
    try:
        return await tache.defer_async(question_id=question_id)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_prechargement_questions(job_queue: App, dossier: str) -> int | None:
    """Met en file le pré-chargement des Questions de formulaire de la Candidature depuis
    l'ATS de son Offre (Greenhouse, Lever) ; `None` s'il y attend déjà."""
    verrou = f"questions:{dossier}"
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_PRECHARGEMENT_QUESTIONS, queueing_lock=verrou, lock=verrou
    )
    try:
        return await tache.defer_async(dossier=dossier)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_ouverture_offre(
    job_queue: App, dossier: str, url: str, onglet: str | None = None
) -> int | None:
    """Met en file l'ordre « Ouvrir l'Offre dans le navigateur supervisé » de la Candidature
    `dossier`, qui remet devant son onglet `onglet` s'il est encore ouvert ; `None` s'il attend
    déjà (un double tap n'ouvre qu'un onglet)."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_OUVRIR_OFFRE, queue=FILE_NAVIGATEUR, queueing_lock=f"ouvrir:{dossier}"
    )
    try:
        return await tache.defer_async(url=url, dossier=dossier, onglet=onglet)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_onglet_ouvert(job_queue: App, dossier: str, onglet: str) -> int:
    """Passe au worker (file `interactif`) l'onglet que le `pilote` vient d'ouvrir pour la
    Candidature."""
    tache = job_queue.configure_task(name=NOM_TRAVAIL_ONGLET_OUVERT, queue=FILE_INTERACTIF)
    return await tache.defer_async(dossier=dossier, onglet=onglet)


async def mettre_en_file_lecture_page(
    job_queue: App, dossier: str, onglet: str | None = None
) -> int | None:
    """Met en file l'ordre « Lire cette page » du `pilote`, sur l'onglet de la Candidature
    s'il est connu ; `None` s'il attend déjà (un double clic ne lit la page qu'une fois)."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_LIRE_PAGE, queue=FILE_NAVIGATEUR, queueing_lock=f"lire:{dossier}"
    )
    try:
        return await tache.defer_async(dossier=dossier, onglet=onglet)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_pre_remplissage(
    job_queue: App, dossier: str, valeurs: dict, onglet: str | None = None
) -> int | None:
    """Met en file l'ordre « Pré-remplir » du `pilote`, sur l'onglet de la Candidature s'il est
    connu ; `None` s'il attend déjà (un double clic ne remplit la page qu'une fois)."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_PRE_REMPLIR,
        queue=FILE_NAVIGATEUR,
        queueing_lock=f"pre-remplir:{dossier}",
    )
    try:
        return await tache.defer_async(dossier=dossier, valeurs=valeurs, onglet=onglet)
    except AlreadyEnqueued:
        return None


async def mettre_en_file_pre_remplissage_fait(
    job_queue: App,
    dossier: str,
    *,
    resultat: dict | None = None,
    erreur: str | None = None,
    repli: str | None = None,
) -> int:
    """Passe au worker (file `interactif`) ce que le `pilote` a pré-rempli, ou pourquoi il n'a
    pas pu."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_PRE_REMPLISSAGE_FAIT,
        queue=FILE_INTERACTIF,
        lock=f"pre-remplissage:{dossier}",
    )
    if resultat is not None:
        return await tache.defer_async(dossier=dossier, resultat=resultat, repli=repli)
    return await tache.defer_async(dossier=dossier, erreur=erreur)


async def mettre_en_file_fermeture_onglet(job_queue: App, onglet: str) -> int | None:
    """Met en file l'ordre du `pilote` de fermer l'onglet qu'il avait ouvert pour une
    Candidature ; `None` s'il attend déjà."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_FERMER_ONGLET, queue=FILE_NAVIGATEUR, queueing_lock=f"fermer:{onglet}"
    )
    try:
        return await tache.defer_async(onglet=onglet)
    except AlreadyEnqueued:
        return None


async def fermer_l_onglet_sans_echec(job_queue: App, onglet: str | None) -> None:
    """Met en file la fermeture de l'onglet d'une Candidature finie, déjà commitée : un échec de
    la file est journalisé (l'onglet reste ouvert), il ne fait pas échouer le geste."""
    if onglet is None:
        return
    try:
        await mettre_en_file_fermeture_onglet(job_queue, onglet)
    except Exception:
        logger.exception("fermeture de l'onglet %s non mise en file", onglet)


async def mettre_en_file_questions_page(
    job_queue: App,
    dossier: str,
    *,
    page: dict | None = None,
    erreur: str | None = None,
    repli: str | None = None,
    cadres_ignores: Sequence[str] = (),
) -> int:
    """Passe au worker (file `interactif`) ce que le `pilote` ou l'extension a lu de la page, et
    pourquoi c'est l'onglet actif (`repli`), ou pourquoi il n'a pas pu la lire. Le verrou
    fait passer les lectures d'une Candidature une par une."""
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_QUESTIONS_PAGE, queue=FILE_INTERACTIF, lock=f"questions:{dossier}"
    )
    if page is not None:
        return await tache.defer_async(
            dossier=dossier, page=page, repli=repli, cadres_ignores=list(cadres_ignores)
        )
    return await tache.defer_async(dossier=dossier, erreur=erreur)


async def mettre_en_file_lecture_alertes(job_queue: App) -> int | None:
    """Met en file la lecture des emails d'alerte ; `None` si elle y attend déjà : elle lira
    aussi les messages relevés depuis. Une seule lecture à la fois, pour qu'un message ne soit
    jamais lu deux fois en même temps."""
    verrou = "lecture_alertes"
    tache = job_queue.configure_task(
        name=NOM_TRAVAIL_LECTURE_ALERTES, queueing_lock=verrou, lock=verrou
    )
    try:
        return await tache.defer_async()
    except AlreadyEnqueued:
        return None


def job_queue_depuis_url(database_url: str) -> App:
    """Côté web : une application procrastinate sans tâches, qui ne fait que mettre en file."""
    return App(connector=connector_depuis_url(database_url))
