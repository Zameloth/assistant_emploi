"""L'application procrastinate : travaux, tâches planifiées et leurs heartbeats."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from functools import cache
from typing import Unpack

import httpx
from procrastinate import App, BaseConnector, JobContext, RetryStrategy
from procrastinate.app import WorkerOptions
from pydantic_ai.exceptions import ModelAPIError
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError, NoResultFound
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from assistant_emploi.adequation.contexte import ContexteIndisponible
from assistant_emploi.adequation.pipeline import PipelineAdequation
from assistant_emploi.collecte.alertes.lecture import lire_alertes
from assistant_emploi.collecte.ats import (
    Ats,
    ClientRegule,
    ErreurAts,
    TransportHttpx,
    registre_ats,
)
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.polling import actualiser_alias
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.depot.client import client_depot
from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReelle
from assistant_emploi.llm.traces import traces_du_processus
from assistant_emploi.navigateur.port import PageLue
from assistant_emploi.navigateur.pre_remplissage import PreRemplissage
from assistant_emploi.notifications.alerte import envoyer_alerte_immediate
from assistant_emploi.notifications.reglages import depuis_reglages as push_depuis_reglages
from assistant_emploi.redaction.choix_du_profil import (
    ChoixAReprendre,
    ProposeurDeChoix,
    choix_a_proposer,
)
from assistant_emploi.redaction.formulaire import (
    completer_les_options,
    enregistrer_lecture_page,
    enregistrer_pre_remplissage,
    noter_echec_lecture_page,
    noter_echec_pre_remplissage,
    oublier_onglet,
    precharger_depuis_l_ats,
    retenir_onglet,
)
from assistant_emploi.redaction.generation import (
    AdequationEnAttente,
    GenerateurDossier,
    PasseAReprendre,
    RedactionAReprendre,
)
from assistant_emploi.redaction.outils import toolset_redaction
from assistant_emploi.redaction.questions_page import (
    QuestionsLues,
    Trieur,
    TrieurLLM,
    questions_de_la_page,
)
from assistant_emploi.redaction.reponses import GenerateurReponse, ReponseAReprendre
from assistant_emploi.travaux import (
    FILE_INTERACTIF,
    FILE_PAR_DEFAUT,
    NOM_TRAVAIL_ADEQUATION,
    NOM_TRAVAIL_ALERTE_IMMEDIATE,
    NOM_TRAVAIL_CHOIX_DU_PROFIL,
    NOM_TRAVAIL_DEMO,
    NOM_TRAVAIL_GENERATION_DOSSIER,
    NOM_TRAVAIL_LECTURE_ALERTES,
    NOM_TRAVAIL_ONGLET_OUVERT,
    NOM_TRAVAIL_PRE_REMPLISSAGE_FAIT,
    NOM_TRAVAIL_PRECHARGEMENT_QUESTIONS,
    NOM_TRAVAIL_QUESTIONS_PAGE,
    NOM_TRAVAIL_REGENERATION_DOSSIER,
    NOM_TRAVAIL_REPONSE,
    NOM_TRAVAIL_VERIFICATION_DOSSIER,
    adequations_depuis_un_fil,
    connector_depuis_url,
    fermer_l_onglet_sans_echec,
    mettre_en_file_alerte_immediate,
    mettre_en_file_choix_du_profil,
    mettre_en_file_reponse,
    mettre_en_file_verification_dossier,
)
from assistant_emploi.worker import processus
from assistant_emploi.worker.entreprises_cibles import ajouter_entreprise_de_l_offre
from assistant_emploi.worker.planification import TACHES_PLANIFIEES, TachePlanifiee
from assistant_emploi.worker.rattrapage import remettre_en_file_sans_adequation
from assistant_emploi.worker.reprise import reprendre_travaux_abandonnes

logger = logging.getLogger(__name__)


REPRISE_ADEQUATION = RetryStrategy(
    max_attempts=4,
    exponential_wait=10,
    retry_exceptions={ContexteIndisponible, ModelAPIError, httpx.HTTPError, OSError},
)
"""Les pannes passagères (service Dépôt, OpenRouter, réseau) sont reprises après 10 s, 100 s
puis 17 min environ ; le Pré-tri déjà fait n'est pas repayé."""


REPRISE_GENERATION_DOSSIER = RetryStrategy(
    max_attempts=7,
    exponential_wait=5,
    retry_exceptions={AdequationEnAttente, RedactionAReprendre},
)
"""Seule l'attente de l'Adéquation, avant tout appel au LLM, est reprise (5 s, 25 s, 2 min,
10 min, 52 min puis 4 h 20 environ), plus la reprise unique qu'accorde le générateur après une
erreur transitoire du fournisseur. Tout autre échec est enregistré sur le Dossier."""


REPRISE_VERIFICATION_DOSSIER = RetryStrategy(
    max_attempts=5, exponential_wait=10, retry_exceptions={PasseAReprendre}
)
"""Une Passe de vérification interrompue par le fournisseur est reprise après 10 s, 100 s,
17 min puis 2 h 47 environ ; un autre échec est noté sur le Dossier (`erreur_passe`)."""


REPRISE_REPONSE = RetryStrategy(
    max_attempts=4, exponential_wait=10, retry_exceptions={ReponseAReprendre}
)
"""Seules les reprises qu'accorde le générateur après une erreur transitoire du fournisseur
sont faites (10 s, 100 s, 17 min) ; au-delà, il note l'échec sur la Question : elle ne reste
jamais « à générer » faute de tentatives."""


REPRISE_CHOIX_DU_PROFIL = RetryStrategy(
    max_attempts=2, exponential_wait=5, retry_exceptions={ChoixAReprendre}
)
"""Une panne passagère (fournisseur, service Dépôt) est reprise après 5 s puis 25 s : l'utilisateur
attend devant le formulaire. La dernière tentative note l'échec sur la Question."""


REPRISE_PRECHARGEMENT = RetryStrategy(
    max_attempts=4, exponential_wait=10, retry_exceptions={ErreurAts, httpx.HTTPError}
)
"""Un ATS indisponible est réessayé après 10 s, 100 s puis 17 min environ."""


REPRISE_LECTURE_ALERTES = RetryStrategy(max_attempts=3, exponential_wait=10)
"""Une lecture interrompue (base indisponible) est reprise après 10 s puis 100 s ; l'erreur
d'un message, elle, est notée sur lui (`en_erreur`) sans faire échouer la lecture."""


class AlerteNonRecue(RuntimeError):
    """Aucun appareil n'a reçu l'Alerte immédiate de cette Offre."""


REPRISE_ALERTE_IMMEDIATE = RetryStrategy(max_attempts=5, exponential_wait=10)
"""Une Alerte qu'aucun appareil n'a reçue (réseau, service de push, clés VAPID absentes) est
reprise après 10 s, 100 s, 17 min puis 2 h 47 environ ; l'Adéquation n'est jamais refaite."""


@cache
def _generateur_dossier() -> GenerateurDossier:
    """Le générateur du processus, assemblé au premier travail de génération."""
    reglages = Settings()
    return GenerateurDossier(
        engine=get_engine(),
        socle=processus.socle_du_processus(),
        depot=client_depot(reglages),
        toolset=toolset_redaction(reglages),
        horloge=HorlogeReelle(),
        push=push_depuis_reglages(reglages),
    )


@cache
def _generateur_reponse() -> GenerateurReponse:
    """Le générateur des Réponses du processus, assemblé au premier travail."""
    reglages = Settings()
    return GenerateurReponse(
        engine=get_engine(),
        socle=processus.socle_du_processus(),
        depot=client_depot(reglages),
        horloge=HorlogeReelle(),
    )


@cache
def _proposeur_de_choix() -> ProposeurDeChoix:
    """Les Choix proposés tirés du Profil, à l'étage `triage`, assemblés au premier travail."""
    return ProposeurDeChoix(
        engine=get_engine(),
        socle=processus.socle_du_processus(),
        depot=client_depot(Settings()),
        horloge=HorlogeReelle(),
    )


async def _mettre_en_file_les_choix(app: App, dossier: str) -> None:
    """Après une lecture ou un pré-chargement : les Questions à choix hors des règles."""
    a_proposer = await processus.en_session(lambda session: choix_a_proposer(session, dossier))
    for question_id in a_proposer:
        await mettre_en_file_choix_du_profil(app, question_id)


@cache
def _registre_questions() -> dict[str, Ats]:
    return registre_ats(ClientRegule(TransportHttpx()))


@cache
def _trieur() -> Trieur:
    """Le tri des champs incertains de « Lire cette page », à l'étage `triage`."""
    return TrieurLLM(processus.socle_du_processus())


async def _precharger(dossier: str) -> list[int]:
    """Le pré-chargement des Questions par les API publiques des ATS, hors de la boucle."""
    return await asyncio.to_thread(
        precharger_depuis_l_ats,
        get_engine(),
        _registre_questions(),
        dossier,
        moment=HorlogeReelle().maintenant(),
    )


async def _completer(dossier: str, page: PageLue, lues: QuestionsLues) -> QuestionsLues:
    """Les options des menus fermés de la page, par les API des ATS, hors de la boucle."""
    return await asyncio.to_thread(
        completer_les_options, get_engine(), _registre_questions(), dossier, page, lues
    )


@cache
def _pipeline_adequation() -> PipelineAdequation:
    """Le pipeline du processus, assemblé au premier travail d'Adéquation."""
    reglages = Settings()
    return PipelineAdequation.depuis_reglages(
        reglages,
        get_engine(),
        processus.client_ats_du_processus(),
        client_site=processus.client_site_du_processus(),
        # Lecture coupée : pas de lecteur, donc pas de client HTTP ouvert pour rien.
        pages_linkedin=processus.pages_linkedin_du_processus()
        if reglages.linkedin_lecture
        else None,
    )


async def _a_l_aveugle(offre_id: int) -> bool:
    return await processus.en_session(lambda session: est_a_l_aveugle(session, offre_id))


async def _offre_absorbee(offre_id: int) -> bool:
    """L'Offre n'existe plus : une fusion l'a fait disparaître (#153) depuis la mise en file."""
    return await processus.en_session(lambda session: session.get(OffreCanonique, offre_id) is None)


async def _ajouter_l_entreprise_cible(offre_id: int) -> None:
    """L'ajout automatique de l'entreprise de l'Offre aux Entreprises cibles. Un échec (service
    Dépôt, ATS) est journalisé sans faire échouer l'Adéquation : la prochaine Offre de cette
    entreprise qui passe le Pré-tri le retentera."""
    try:
        await asyncio.to_thread(
            ajouter_entreprise_de_l_offre,
            processus.depot_du_processus(),
            get_engine(),
            processus.client_ats_du_processus(),
            offre_id,
            processus.horloge_du_processus(),
        )
    except Exception:
        logger.exception("Offre %s : ajout automatique de son Entreprise cible en échec", offre_id)


def construire_app(
    connector: BaseConnector,
    heartbeats: Heartbeats,
    taches: tuple[TachePlanifiee, ...] = TACHES_PLANIFIEES,
    pipeline_adequation: Callable[[], PipelineAdequation] = _pipeline_adequation,
    generateur_dossier: Callable[[], GenerateurDossier] = _generateur_dossier,
    generateur_reponse: Callable[[], GenerateurReponse] = _generateur_reponse,
    proposeur_de_choix: Callable[[], ProposeurDeChoix] = _proposeur_de_choix,
    precharger: Callable[[str], Awaitable[list[int]]] = _precharger,
    trieur: Callable[[], Trieur] = _trieur,
    completer: Callable[[str, PageLue, QuestionsLues], Awaitable[QuestionsLues]] = _completer,
) -> App:
    """`pipeline_adequation`, `generateur_dossier`, `generateur_reponse`, `proposeur_de_choix`,
    `precharger`, `trieur` et `completer` fournissent ce que les travaux utilisent ; par défaut,
    ceux des réglages de l'environnement, assemblés au premier travail."""
    app = App(connector=connector)

    @app.task(name=NOM_TRAVAIL_DEMO)
    async def saluer(nom: str) -> None:
        """Travail de démonstration, mis en file par web."""
        logger.info("Bonjour %s", nom)

    @app.task(name=NOM_TRAVAIL_ADEQUATION, retry=REPRISE_ADEQUATION)
    async def evaluer_offre(offre_id: int, reevaluer: bool = False) -> None:
        """Pré-tri, texte complet et Adéquation complète d'une Offre ; idempotent. Une
        réévaluation (rattrapage du texte des Offres LinkedIn) n'envoie aucune notification :
        ni la neutre d'une Offre à l'aveugle, que l'utilisateur a déjà reçue, ni une Alerte
        immédiate. L'Offre absorbée par une fusion (#153) avant ou pendant le travail n'a plus
        rien à évaluer : il se termine."""
        try:
            if reevaluer:
                await pipeline_adequation().evaluer(offre_id, reevaluer=True)
                return
            adequation = await pipeline_adequation().evaluer(offre_id)
        except (NoResultFound, IntegrityError, StaleDataError):
            if not await _offre_absorbee(offre_id):
                raise
            logger.info("Offre %s absorbée par une fusion : rien à évaluer", offre_id)
            return
        if adequation is not None and (adequation.alerte_immediate or await _a_l_aveugle(offre_id)):
            # Une Offre à l'aveugle reçoit une notification neutre, jamais d'Alerte immédiate.
            await mettre_en_file_alerte_immediate(app, offre_id)
        await _ajouter_l_entreprise_cible(offre_id)

    @app.task(name=NOM_TRAVAIL_ALERTE_IMMEDIATE, retry=REPRISE_ALERTE_IMMEDIATE)
    async def alerter(offre_id: int) -> None:
        """Envoie l'Alerte immédiate de l'Offre ; échoue, donc est réessayée, tant qu'aucun
        appareil ne l'a reçue."""
        push = processus.push_du_processus()
        resultat = await processus.en_session(
            lambda session: envoyer_alerte_immediate(
                session, push, offre_id, horloge=processus.horloge_du_processus()
            )
        )
        if resultat is not None and resultat.envoyees == 0:
            raise AlerteNonRecue(offre_id)

    @app.task(name=NOM_TRAVAIL_GENERATION_DOSSIER, retry=REPRISE_GENERATION_DOSSIER)
    async def generer_dossier(dossier: str) -> None:
        """Rédige, compile et vérifie le Dossier de candidature, dès « Je postule ». Si la
        Passe de vérification a échoué, elle est remise en file seule."""
        lu = await generateur_dossier().generer(dossier)
        if lu.statut == "pret_a_relire" and lu.passe is None:
            await mettre_en_file_verification_dossier(app, dossier)

    @app.task(name=NOM_TRAVAIL_VERIFICATION_DOSSIER, retry=REPRISE_VERIFICATION_DOSSIER)
    async def verifier_dossier(dossier: str) -> None:
        """Relance les vérifications et la Passe de vérification après une édition directe."""
        await generateur_dossier().reverifier(dossier)

    @app.task(
        name=NOM_TRAVAIL_REGENERATION_DOSSIER, retry=REPRISE_GENERATION_DOSSIER, pass_context=True
    )
    async def regenerer_dossier(contexte: JobContext, dossier: str) -> None:
        """Termine un Tour de relecture : régénère le Dossier avec le retour libre de l'utilisateur.
        Une erreur transitoire du fournisseur est reprise comme à la génération ; tout autre échec
        est noté sur le Dossier. Si la Passe de vérification a échoué, elle est remise en file
        seule."""
        # La dernière tentative que procrastinate permet n'accorde aucune reprise : le tour est
        # alors clos en échec, jamais laissé en cours sans travail en file.
        assert contexte.job is not None
        derniere = contexte.job.attempts >= (REPRISE_GENERATION_DOSSIER.max_attempts or 0)
        lu = await generateur_dossier().regenerer(dossier, reprise_permise=not derniere)
        # Après un tour, l'ancien rapport de la passe reste (`passe` n'est pas vide) : c'est
        # `erreur_passe` qui dit l'échec de la nouvelle passe.
        if lu.statut == "pret_a_relire" and lu.erreur_passe is not None:
            await mettre_en_file_verification_dossier(app, dossier)

    @app.task(name=NOM_TRAVAIL_REPONSE, retry=REPRISE_REPONSE)
    async def repondre(question_id: int) -> None:
        """Rédige et vérifie la Réponse à une Question de formulaire."""
        await generateur_reponse().repondre(question_id)

    @app.task(name=NOM_TRAVAIL_PRECHARGEMENT_QUESTIONS, retry=REPRISE_PRECHARGEMENT)
    async def precharger_questions(dossier: str) -> None:
        """Pré-charge les Questions publiées par l'ATS de l'Offre, dès « en préparation », et
        met en file la Réponse de chacune des nouvelles, et les Choix à tirer du Profil."""
        for question_id in await precharger(dossier):
            await mettre_en_file_reponse(app, question_id)
        await _mettre_en_file_les_choix(app, dossier)

    @app.task(name=NOM_TRAVAIL_CHOIX_DU_PROFIL, retry=REPRISE_CHOIX_DU_PROFIL, pass_context=True)
    async def proposer_un_choix(contexte: JobContext, question_id: int) -> None:
        """Cherche dans le Profil le Choix proposé d'une Question à choix (#131). La dernière
        tentative n'accorde plus de reprise : la Question ne reste jamais en attente."""
        assert contexte.job is not None
        derniere = contexte.job.attempts >= (REPRISE_CHOIX_DU_PROFIL.max_attempts or 0)
        await proposeur_de_choix().proposer(question_id, reprise_permise=not derniere)

    @app.task(name=NOM_TRAVAIL_QUESTIONS_PAGE)
    async def questions_de_la_page_lue(
        dossier: str,
        page: dict | None = None,
        erreur: str | None = None,
        repli: str | None = None,
        cadres_ignores: Sequence[str] = (),
    ) -> None:
        """« Lire cette page » (#65), après le `pilote` ou l'extension (#126) : tire les
        Questions de la page lue (heuristiques, puis tri à l'étage `triage`, et les options
        des menus fermés par l'API de l'ATS), les ajoute
        à la Candidature et met la Réponse de chacune des nouvelles en file, puis les Choix à tirer
        du Profil (#131) ; ou note que la
        lecture a échoué. Sans reprise : un tri indisponible est noté dans la
        lecture, l'utilisateur la relance."""

        def noter_l_echec() -> None:
            moment = processus.horloge_du_processus().maintenant()
            with Session(get_engine()) as session, session.begin():
                noter_echec_lecture_page(
                    session, dossier, erreur or "Lecture impossible.", moment=moment
                )

        if page is None:
            await asyncio.to_thread(noter_l_echec)
            return
        lue = PageLue.model_validate(page)
        lues = await completer(dossier, lue, await questions_de_la_page(lue, trieur()))

        def enregistrer() -> list[int]:
            moment = processus.horloge_du_processus().maintenant()
            with Session(get_engine()) as session, session.begin():
                return enregistrer_lecture_page(
                    session,
                    dossier,
                    lue,
                    lues,
                    moment=moment,
                    repli=repli,
                    cadres_ignores=cadres_ignores,
                )

        for question_id in await asyncio.to_thread(enregistrer):
            await mettre_en_file_reponse(app, question_id)
        await _mettre_en_file_les_choix(app, dossier)

    @app.task(name=NOM_TRAVAIL_PRE_REMPLISSAGE_FAIT)
    async def pre_remplissage_fait(
        dossier: str,
        resultat: dict | None = None,
        erreur: str | None = None,
        repli: str | None = None,
    ) -> None:
        """« Pré-remplir » (#95), après le `pilote` : note l'état de chaque champ, que la PWA
        montre, ou pourquoi le pré-remplissage n'a pas eu lieu."""

        def noter() -> None:
            moment = processus.horloge_du_processus().maintenant()
            with Session(get_engine()) as session, session.begin():
                if resultat is None:
                    noter_echec_pre_remplissage(
                        session, dossier, erreur or "Pré-remplissage impossible.", moment=moment
                    )
                else:
                    enregistrer_pre_remplissage(
                        session,
                        dossier,
                        PreRemplissage.model_validate(resultat),
                        moment=moment,
                        repli=repli,
                    )

        await asyncio.to_thread(noter)

    @app.task(name=NOM_TRAVAIL_ONGLET_OUVERT)
    async def onglet_ouvert(dossier: str, onglet: str) -> None:
        """Retient l'onglet que le `pilote` a ouvert pour la Candidature (#118). Si elle a été
        envoyée ou abandonnée avant (le pilote et le worker passent après le geste), l'onglet
        est oublié aussitôt et sa fermeture mise en file. Retenu d'abord, vérifié ensuite : un
        geste qui tombe entre les deux trouve l'onglet et le ferme lui-même."""

        def retenir() -> bool:
            with Session(get_engine()) as session, session.begin():
                return retenir_onglet(session, dossier, onglet)

        def oublier() -> str | None:
            with Session(get_engine()) as session, session.begin():
                return oublier_onglet(session, dossier)

        if not await asyncio.to_thread(retenir):
            logger.info("onglet %s non retenu : %s n'a pas de Dossier", onglet, dossier)
            return
        suivi = await asyncio.to_thread(processus.depot_du_processus().suivi, dossier)
        if suivi.etat not in ("en_preparation", "prete"):
            await fermer_l_onglet_sans_echec(app, await asyncio.to_thread(oublier))

    @app.task(name=NOM_TRAVAIL_LECTURE_ALERTES, retry=REPRISE_LECTURE_ALERTES)
    async def lire_les_alertes() -> None:
        """Remet en file les Offres collectées restées sans Adéquation (lecture précédente
        interrompue), puis lit les emails d'alerte en attente : leurs Offres sont enregistrées,
        et celles qui sont nouvelles partent en Adéquation, message par message, sitôt
        commitées. Les alias d'Entreprise cible sont relus juste avant, pour la déduplication."""
        await remettre_en_file_sans_adequation(app, get_engine())
        await asyncio.to_thread(actualiser_alias, processus.depot_du_processus(), get_engine())
        reglages = Settings()
        await asyncio.to_thread(
            lire_alertes,
            get_engine(),
            processus.horloge_du_processus(),
            mettre_en_file=adequations_depuis_un_fil(app),
            fenetre=timedelta(days=reglages.fenetre_deduplication_jours),
        )

    for tache in taches:
        _enregistrer_planifiee(app, heartbeats, tache)
    return app


def _enregistrer_planifiee(app: App, heartbeats: Heartbeats, tache: TachePlanifiee) -> None:
    @app.periodic(cron=tache.cron, periodic_id=tache.nom, tzinfo=PARIS)
    @app.task(name=f"planifiee.{tache.nom}")
    async def planifiee(timestamp: int) -> None:
        await asyncio.wait_for(tache.executer(app), timeout=tache.delai_max)
        # Atteint seulement si la tâche a réussi : un échec ou un délai dépassé lève avant.
        await asyncio.to_thread(heartbeats.enregistrer_reussite, tache.nom)


def construire_app_depuis_l_environnement() -> App:
    url = Settings().database_url
    return construire_app(
        connector_depuis_url(url), Heartbeats(create_engine(url), HorlogeReelle())
    )


async def demarrer_worker(app: App, **options: Unpack[WorkerOptions]) -> None:
    """Reprend d'abord les travaux laissés par un worker mort, puis travaille.

    Un worker n'est supprimé de la base qu'après le même délai sans heartbeat que celui de la
    reprise : sinon un worker bloqué un instant verrait ses travaux repris trop tôt.
    """
    delai = Settings().delai_worker_mort
    await reprendre_travaux_abandonnes(app, delai)
    options.setdefault("stalled_worker_timeout", delai)
    # Les ordres du navigateur supervisé (file `navigateur`) sont ceux du `pilote`. Deux
    # boucles de concurrence 1 : la file `default`, qui garde ses travaux en série, et la file
    # `interactif`, qui n'attend pas ses longs travaux. Les signaux arrêtent la première ;
    # la seconde est alors annulée, après son travail en cours.
    principale = asyncio.create_task(
        app.run_worker_async(**{**options, "queues": [FILE_PAR_DEFAUT]})
    )
    interactive = asyncio.create_task(
        app.run_worker_async(
            **{
                **options,
                "queues": [FILE_INTERACTIF],
                "name": "worker-interactif",
                "install_signal_handlers": False,
            }
        )
    )
    boucles = {principale, interactive}
    if options.get("wait", True):
        await asyncio.wait(boucles, return_when=asyncio.FIRST_COMPLETED)
        for boucle in boucles:
            boucle.cancel()
    for fin in await asyncio.gather(*boucles, return_exceptions=True):
        if isinstance(fin, BaseException) and not isinstance(fin, asyncio.CancelledError):
            raise fin


def signaler_le_push(reglages: Settings) -> None:
    """Dit au démarrage que le push est désactivé : sans cela, son absence ne laisse aucune
    trace et les Dossiers prêts à relire ne sont jamais annoncés."""
    if push_depuis_reglages(reglages) is None:
        logger.info(
            "Web Push : push désactivé, VAPID_PRIVATE_KEY ou VAPID_SUJET manquant ; "
            "ni les Dossiers prêts à relire, ni le Digest, ni les Alertes immédiates "
            "ne seront envoyés."
        )


def _declarer_les_taches() -> None:
    Heartbeats(get_engine(), HorlogeReelle()).declarer(TACHES_PLANIFIEES)


async def lancer() -> None:
    app = construire_app_depuis_l_environnement()
    await asyncio.to_thread(_declarer_les_taches)
    signaler_le_push(Settings())
    with traces_du_processus(Settings()):
        async with app.open_async():
            await demarrer_worker(app)
