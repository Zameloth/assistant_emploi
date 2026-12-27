"""Les tâches planifiées (cron, Europe/Paris) et la garde de la fenêtre de sauvegarde."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache, partial

from croniter import croniter
from procrastinate import App

from assistant_emploi.collecte.alertes.lecture import alertes_en_attente
from assistant_emploi.collecte.alertes.rattrapage_texte import (
    ARRET_APRES_REFUS_PASSAGERS,
    offres_a_rattraper,
    rattraper,
)
from assistant_emploi.collecte.page import DELAI_PAR_DEFAUT
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.collecte.sites_carriere import lecteurs_de_sites
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.alerte_aveugle import devoiler_les_labellisees
from assistant_emploi.horloge import PARIS, Horloge, HorlogeReelle
from assistant_emploi.messagerie.detection import detecter_transitions
from assistant_emploi.messagerie.filtre import Filtre
from assistant_emploi.messagerie.imap import messagerie_depuis_reglages
from assistant_emploi.messagerie.port import Messagerie
from assistant_emploi.messagerie.releve import relever
from assistant_emploi.notifications.digest import envoyer_digest
from assistant_emploi.suivi.cache import mettre_a_jour_cache
from assistant_emploi.suivi.suggestions import actualiser_suggestions
from assistant_emploi.suivi.tri import actualiser_offres_ignorees
from assistant_emploi.travaux import (
    adequations_depuis_un_fil,
    mettre_en_file_adequation,
    mettre_en_file_lecture_alertes,
)
from assistant_emploi.worker import processus
from assistant_emploi.worker.rattrapage import (
    remettre_en_file_les_offres_jugees_sur_un_extrait,
    remettre_en_file_sans_adequation,
)
from assistant_emploi.worker.reprise import reprendre_travaux_abandonnes

logger = logging.getLogger(__name__)

# Aucune tâche planifiée ne se déclenche pendant la sauvegarde de la base.
DEBUT_FENETRE_SAUVEGARDE = time(3, 45)
FIN_FENETRE_SAUVEGARDE = time(4, 15)


class FenetreDeSauvegardeError(ValueError):
    """Une tâche planifiée se déclencherait pendant la fenêtre de sauvegarde."""


def verifier_hors_fenetre_de_sauvegarde(
    cron: str, horloge: Horloge | None = None, duree: timedelta = timedelta(0)
) -> None:
    """Parcourt l'année courante et la suivante en heure de Paris (changements d'heure
    compris), d'après l'horloge. Avec `duree`, le passage entier, du départ à `départ + duree`,
    doit rester hors de la fenêtre, et non son seul départ.

    Fenêtre par fenêtre plutôt que déclenchement par déclenchement (un cron toutes les 5 min en
    compte 210 000 sur deux ans) : un passage touche la fenêtre `[début, fin]` si et seulement
    s'il part entre `début - duree` et `fin`, donc si le premier départ à partir de
    `début - duree` vient au plus tard à `fin`."""
    annee = (horloge or HorlogeReelle()).aujourd_hui().year
    premier_depart = datetime(annee, 1, 1, tzinfo=PARIS)
    fin = datetime(annee + 2, 1, 1, tzinfo=PARIS)
    jour = premier_depart.date()
    # Le dernier jour compte aussi : un départ du 31 décembre peut en franchir minuit.
    while jour <= fin.date():
        debut_fenetre = datetime.combine(jour, DEBUT_FENETRE_SAUVEGARDE, tzinfo=PARIS)
        fin_fenetre = datetime.combine(jour, FIN_FENETRE_SAUVEGARDE, tzinfo=PARIS)
        # En UTC : le passage à l'heure d'été n'est pas absorbé par l'heure murale.
        depuis = max(debut_fenetre.astimezone(UTC) - duree, premier_depart.astimezone(UTC))
        iterateur = croniter(cron, (depuis - timedelta(seconds=1)).astimezone(PARIS))
        instant = iterateur.get_next(datetime)
        if instant <= fin_fenetre and instant < fin:
            raise FenetreDeSauvegardeError(
                f"{cron!r} se déclenche à {instant:%d/%m %H:%M}"
                + (f" pour {duree.total_seconds():.0f} s" if duree else "")
            )
        jour += timedelta(days=1)


@dataclass(frozen=True)
class TachePlanifiee:
    """Une tâche cron ; son heartbeat n'est mis à jour que si `executer` réussit."""

    nom: str
    cron: str
    executer: Callable[[App], Awaitable[object]]
    delai_max: float = 600.0  # secondes ; au-delà, la tâche échoue
    delai_max_hors_sauvegarde: bool = False
    """Vrai : le passage entier (`delai_max` après le départ) doit éviter la fenêtre de sauvegarde,
    et pas seulement son départ."""
    passages_manques: int = 2
    """Le nombre de passages manqués de suite qui déclenche l'alerte `TacheEnRetard` (pour
    `releve_imap`, `BridgeInjoignable`), une fois écoulé le `delai_max` du dernier."""

    def __post_init__(self) -> None:
        verifier_hors_fenetre_de_sauvegarde(
            self.cron,
            duree=timedelta(seconds=self.delai_max)
            if self.delai_max_hors_sauvegarde
            else timedelta(0),
        )


async def _demo(app: App) -> None:
    """Tâche de démonstration : prouve la chaîne planification, worker, heartbeat."""


async def _cache_des_candidatures(app: App) -> None:
    """Reconstruit le cache des Candidatures dont le `suivi.yaml` a changé (ADR 0001)."""
    await asyncio.to_thread(mettre_a_jour_cache, processus.depot_du_processus(), get_engine())


async def _suggestions(app: App) -> None:
    """Suggère la Relance et le passage à « sans réponse » dus selon `attentes.yaml`."""
    await asyncio.to_thread(
        actualiser_suggestions,
        processus.depot_du_processus(),
        get_engine(),
        processus.horloge_du_processus(),
    )


async def _offres_ignorees(app: App) -> None:
    """Passe en « ignorée » les Offres du Tri restées sans décision (délai d'`attentes.yaml`)."""
    await asyncio.to_thread(
        actualiser_offres_ignorees,
        processus.depot_du_processus(),
        get_engine(),
        processus.horloge_du_processus(),
    )


async def _devoilement_des_labels(app: App) -> None:
    """Le Dépôt l'emporte : dévoile les Offres d'alerte dont le fichier de Label existe (poussé à
    la main, base restaurée, commit perdu) et remet leur Adéquation en file, ce qui ajoute leur
    Entreprise cible différée. Hors du Tri : une panne du Dépôt n'y est pas visible."""
    depot = processus.depot_du_processus()
    horloge = processus.horloge_du_processus()
    devoilees = await processus.en_session(lambda s: devoiler_les_labellisees(s, depot, horloge))
    for offre_id in devoilees:
        await mettre_en_file_adequation(app, offre_id)


class DigestNonRecu(RuntimeError):
    """Des Offres sont à annoncer, mais aucun appareil n'a reçu le Digest."""


async def _digest(app: App) -> None:
    """Envoie le Digest du jour. La tâche échoue (pas de heartbeat) si le push n'est pas
    configuré, ou si aucun appareil n'a reçu un Digest dû ; un jour sans nouvelle Offre est un
    succès."""
    push = processus.push_du_processus()
    resultat = await processus.en_session(
        lambda session: envoyer_digest(session, push, horloge=processus.horloge_du_processus())
    )
    if resultat is not None and resultat.envoyees == 0:
        raise DigestNonRecu(f"{resultat.echecs} appareil(s) en échec, aucun n'a reçu le Digest")


def tache_digest(heure: time) -> TachePlanifiee:
    """Le Digest quotidien à `heure` (Paris) ; refusée dans la fenêtre de sauvegarde."""
    return TachePlanifiee(
        "digest",
        f"{heure.minute} {heure.hour} * * *",
        _digest,
        passages_manques=1,  # un Digest manqué se voit le jour même
    )


class LinkedInBloque(RuntimeError):
    """Le rattrapage s'est arrêté après des refus passagers d'affilée sans lire une seule page."""


async def _rattrapage_linkedin(app: App) -> None:
    """Lit la page des Offres d'alerte LinkedIn évaluées sans texte, au plus
    `LINKEDIN_RATTRAPAGE_PLAFOND` par passage, et remet en file la réévaluation de celles dont le
    texte est arrivé : le même code que la commande `rattrapage_texte`, sur l'App déjà ouverte du
    worker. Interrupteur coupé : aucune requête, la tâche réussit. Arrêt après N refus passagers
    d'affilée sans aucune page lue : le bilan est journalisé, puis la tâche échoue (pas de
    heartbeat : LinkedIn bloque sans doute) ; un arrêt après au moins une lecture est un succès."""
    reglages = Settings()
    if not reglages.linkedin_lecture:
        logger.info("Rattrapage LinkedIn : lecture coupée (LINKEDIN_LECTURE=false), rien à faire")
        return
    engine = get_engine()
    lot = (await asyncio.to_thread(offres_a_rattraper, engine)).plafonne(
        reglages.linkedin_rattrapage_plafond
    )
    bilan = await rattraper(
        engine,
        lot,
        processus.pages_linkedin_du_processus(),
        app,
        processus.horloge_du_processus(),
        ARRET_APRES_REFUS_PASSAGERS,
    )
    logger.info("Rattrapage LinkedIn : %s", bilan.en_log())
    if bilan.arrete and bilan.lues == 0:
        raise LinkedInBloque(f"{bilan.passagers} refus passagers d'affilée, aucune page lue")


def tache_rattrapage_linkedin(reglages: Settings) -> TachePlanifiee:
    """Le rattrapage nocturne du texte des Offres LinkedIn (cron réglable, #106). Une lecture
    attend `linkedin_delai_lectures`, plus l'attente HTTP (10 s), le tout doublé si elle se replie
    sur `/jobs/view` : le délai maximal couvre le plafond d'Offres par passage, avec une marge de
    2 min, et le passage entier doit éviter la fenêtre de sauvegarde (le 29 mars, 2 h 15 n'existe
    pas et le cron part à 3 h : 3 h 42 au plus tard).

    Limites connues : le passage est supposé partir à l'heure du cron (un arriéré dans la file, à
    concurrence de 1, le décalerait) ; le délai d'attente d'httpx vaut par opération (connexion,
    lecture), pas pour toute la requête, donc `delai_max` n'est pas un majorant strict : un
    dépassement fait échouer la tâche sans heartbeat, les textes déjà posés restent."""
    par_lecture = 2 * (reglages.linkedin_delai_lectures + DELAI_PAR_DEFAUT)
    return TachePlanifiee(
        "rattrapage_linkedin",
        reglages.linkedin_rattrapage_cron,
        _rattrapage_linkedin,
        delai_max=reglages.linkedin_rattrapage_plafond * par_lecture + 120.0,
        delai_max_hors_sauvegarde=True,
    )


async def _reevaluation_extraits(app: App, plafond: int) -> None:
    """Remet en file la réévaluation des Offres jugées sur un extrait dont le texte complet est
    arrivé depuis, au plus `plafond` par passage : le budget LLM est borné par nuit. Les travaux
    passent après la tâche, dans la file `default`."""
    mises_en_file = await remettre_en_file_les_offres_jugees_sur_un_extrait(
        app, get_engine(), plafond=plafond
    )
    logger.info("Réévaluation des Offres jugées sur un extrait : %s mises en file", mises_en_file)


def tache_reevaluation_extraits(reglages: Settings) -> TachePlanifiee:
    """La réévaluation nocturne des Offres jugées sur un extrait (cron et plafond réglables,
    #112). La tâche est un travail de la file `default`, que le worker sert à une concurrence de
    1 : quand elle tourne, aucune Adéquation n'est en cours, et une réévaluation encore en attente
    (celles du rattrapage LinkedIn, par exemple) refuse la seconde par son verrou de file. Les
    deux tâches ont chacune leur plafond."""
    return TachePlanifiee(
        "reevaluation_extraits",
        reglages.reevaluation_extraits_cron,
        partial(_reevaluation_extraits, plafond=reglages.reevaluation_extraits_plafond),
    )


@lru_cache
def _messagerie() -> Messagerie:
    """La messagerie du processus : IMAP vers Proton Bridge, d'après les réglages."""
    return messagerie_depuis_reglages(Settings())


async def _releve_imap(app: App) -> None:
    """Relève la boîte de réception, `Folders/Alertes` et les Envoyés, puis met en file la
    lecture des emails d'alerte s'il en reste à lire, de cette Relève ou d'une précédente
    arrêtée avant de la mettre en file. Bridge injoignable : la tâche échoue, donc le heartbeat
    vieillit."""
    filtre = Filtre(tuple(Settings().messagerie_expediteurs_ecartes))
    engine = get_engine()
    await asyncio.to_thread(
        relever, _messagerie(), engine, processus.horloge_du_processus(), filtre
    )
    if await asyncio.to_thread(alertes_en_attente, engine):
        await mettre_en_file_lecture_alertes(app)


async def _detection_transitions(app: App) -> None:
    """Transforme les messages relevés en Suggestions « À confirmer » : rattachement à une
    Candidature, classement des emails reçus, détection des Relances et Envois dans les
    Envoyés. Rien n'est appliqué au Dépôt emploi."""
    await detecter_transitions(
        processus.depot_du_processus(),
        get_engine(),
        processus.socle_du_processus(),
        processus.horloge_du_processus(),
    )


async def _polling_entreprises_cibles(app: App) -> None:
    """Remet en file les Offres collectées restées sans Adéquation (polling ou lecture des
    alertes interrompus), puis lit le board de chaque Entreprise cible et met en file
    l'Adéquation de ses nouvelles Offres, board par board."""
    reglages = Settings()
    engine = get_engine()
    await remettre_en_file_sans_adequation(app, engine)
    await asyncio.to_thread(
        poller_entreprises_cibles,
        processus.depot_du_processus(),
        engine,
        processus.client_ats_du_processus(),
        processus.horloge_du_processus(),
        mettre_en_file=adequations_depuis_un_fil(app),
        fenetre=timedelta(days=reglages.fenetre_deduplication_jours),
        lectures_avant_disparition=reglages.lectures_avant_disparition,
        sites=lecteurs_de_sites(processus.client_site_du_processus()),
    )


# `passages_manques` : environ une heure d'échecs pour une tâche fréquente. Celles de 3 h et de 4 h
# ont neuf passages par nuit : dix, soit une nuit entière manquée, puis le début de la suivante.
TACHES_PLANIFIEES: tuple[TachePlanifiee, ...] = (
    TachePlanifiee(nom="demo", cron="0,30 8-20 * * *", executer=_demo),
    # Reprise toutes les 5 minutes, sauf de 3 h 43 à 4 h 16 : les trois crons se complètent
    # autour de la fenêtre de sauvegarde. Le worker reprend aussi les travaux à son démarrage.
    TachePlanifiee(
        "reprise_travaux_abandonnes",
        "2-57/5 0-2,5-23 * * *",
        reprendre_travaux_abandonnes,
        passages_manques=12,
    ),
    TachePlanifiee(
        "reprise_travaux_abandonnes_3h",
        "2-42/5 3 * * *",
        reprendre_travaux_abandonnes,
        passages_manques=10,
    ),
    TachePlanifiee(
        "reprise_travaux_abandonnes_4h",
        "17-57/5 4 * * *",
        reprendre_travaux_abandonnes,
        passages_manques=10,
    ),
    # Le service Dépôt tire toutes les 5 minutes : le cache suit, autour de la sauvegarde.
    TachePlanifiee(
        "cache_candidatures", "1-56/5 0-2,5-23 * * *", _cache_des_candidatures, passages_manques=12
    ),
    TachePlanifiee(
        "cache_candidatures_3h",
        "1-41/5 3 * * *",
        _cache_des_candidatures,
        passages_manques=10,
    ),
    TachePlanifiee(
        "cache_candidatures_4h",
        "16-56/5 4 * * *",
        _cache_des_candidatures,
        passages_manques=10,
    ),
    # Relève IMAP toutes les 10 minutes de 6 h à 22 h 55 : le cron évite de lui-même la
    # sauvegarde, et un mail reçu la nuit est relevé à 6 h 05.
    TachePlanifiee("releve_imap", "5-55/10 6-22 * * *", _releve_imap, passages_manques=5),
    # Trois minutes après chaque Relève : la détection lit ce qu'elle vient de stocker.
    TachePlanifiee(
        "detection_transitions", "8-58/10 6-22 * * *", _detection_transitions, passages_manques=5
    ),
    # Les délais se comptent en jours : une fois par heure en journée suffit.
    TachePlanifiee("suggestions", "25 7-20 * * *", _suggestions),
    # Un délai en jours : une passe par jour, avant le réveil de l'utilisateur.
    TachePlanifiee(
        "offres_ignorees",
        "10 6 * * *",
        _offres_ignorees,
    ),
    # Cas rare (fichier poussé à la main, base restaurée) : un rattrapage toutes les 10 minutes.
    TachePlanifiee(
        "devoilement_des_labels", "4-54/10 6-22 * * *", _devoilement_des_labels, passages_manques=5
    ),
    # Couverture directe : le board des Entreprises cibles toutes les 2 h, de 8 h à 20 h. Un
    # gros board SmartRecruiters (détail de chaque Offre) peut prendre plusieurs minutes.
    TachePlanifiee(
        "polling_entreprises_cibles",
        "0 8-20/2 * * *",
        _polling_entreprises_cibles,
        delai_max=1800.0,
    ),
    # Une notification par jour, à l'heure de DIGEST_HEURE (hors sauvegarde, vérifié ici).
    tache_digest(Settings().digest_heure),
    # La nuit (LINKEDIN_RATTRAPAGE_CRON) : lit le texte des Offres d'alerte LinkedIn restées sans,
    # au plus LINKEDIN_RATTRAPAGE_PLAFOND par passage.
    tache_rattrapage_linkedin(Settings()),
    # La nuit (REEVALUATION_EXTRAITS_CRON) : réévalue les Offres jugées sur un extrait dont le
    # texte complet est arrivé, au plus REEVALUATION_EXTRAITS_PLAFOND par passage.
    tache_reevaluation_extraits(Settings()),
)
