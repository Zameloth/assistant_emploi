"""Polling des Entreprises cibles : la couverture directe.

Usage, depuis la tâche planifiée `polling_entreprises_cibles` (toutes les 2 h, de 8 h à 20 h) :

    poller_entreprises_cibles(depot, engine, client, horloge, mettre_en_file=en_file, fenetre=f)
    # `en_file` reçoit les Offres créées par chaque board, sitôt commitées

Le board de chaque Entreprise cible à accès ATS de `entreprises_cibles.yaml` est lu par l'API de
son ATS ; seules les Offres que l'assistant ne connaît pas encore sont enregistrées. Après une
lecture réussie et non vide, les Offres que le board listait et qui n'y figurent plus comptent une
absence ; au bout de `lectures_avant_disparition` lectures de suite, elles sont déclarées disparues
de leur Source, et leur Candidature en préparation ou prête reçoit une Suggestion d'abandon. Aucune
transaction n'est ouverte pendant un appel à l'ATS.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Engine, delete, or_, select, update
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.adaptateurs import Lever, SmartRecruiters, registre_ats
from assistant_emploi.collecte.ats.client import Client, Reponse
from assistant_emploi.collecte.ats.port import Ats, BoardInconnu, ErreurAts, OffreAts
from assistant_emploi.collecte.ats.texte import extraire_ville, lieu_hors_france
from assistant_emploi.collecte.dedup import FENETRE_PAR_DEFAUT
from assistant_emploi.collecte.models import (
    AliasEntrepriseCible,
    Apparition,
    EtatEntrepriseCible,
    OffreCanonique,
)
from assistant_emploi.collecte.service import en_utc, enregistrer_offre
from assistant_emploi.depot.fichiers import AccesAts, EntrepriseCible
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.suivi.suggestions import rendre_caduques_abandons, suggerer_abandons

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultatPolling:
    nouvelles: list[int]
    """Les Offres canoniques créées par ce polling."""
    en_file: list[int]
    """Celles dont l'Adéquation est mise en file (les autres sont écartées avant le Pré-tri)."""


LECTURES_AVANT_DISPARITION = 3
"""Les lectures réussies et non vides de suite sans l'Offre avant de la déclarer disparue de sa
Source (réglable : `Settings.lectures_avant_disparition`)."""

DELAI_PREMIER_PASSAGE = timedelta(days=7)
"""Au premier passage d'un board, seules les Offres publiées depuis ce délai partent en
Adéquation : les plus anciennes sont enregistrées, pour être reconnues ensuite, sans plus."""


def poller_entreprises_cibles(
    depot: Depot,
    engine: Engine,
    client: Client,
    horloge: Horloge,
    *,
    mettre_en_file: Callable[[list[int]], None] = lambda _: None,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
    lectures_avant_disparition: int = LECTURES_AVANT_DISPARITION,
) -> ResultatPolling:
    """Lit le board de chaque Entreprise cible à accès ATS et enregistre ses nouvelles Offres.

    Une Offre que le board listait et qu'il ne liste plus, lecture après lecture réussie et non
    vide (jamais un board vide, un ETag inchangé, un board inconnu ni une panne), est déclarée
    disparue après `lectures_avant_disparition` lectures de suite : voir `_suivre_presence`.

    `mettre_en_file` reçoit, board par board, les Offres créées dont l'Adéquation est à faire,
    sitôt commitées : une panne plus loin ne les perd pas. Sont enregistrées sans être mises en
    file, avec leur motif (`ecartee_du_pre_tri`), les Offres clairement hors de France et, au
    premier passage d'un board, celles publiées il y a plus de 7 jours ou sans date. Un board en
    échec (ATS, réponse illisible) est noté en erreur et n'empêche pas de lire les suivants.
    """
    nouvelles: list[int] = []
    en_file: list[int] = []
    entreprises = depot.entreprises_cibles()
    _synchroniser(engine, entreprises, horloge.maintenant())
    deja_lus: set[str] = set()
    for entreprise in entreprises:
        acces = entreprise.acces
        if not isinstance(acces, AccesAts):
            continue  # les endpoints de site carrière ne sont pas encore lus
        if (board := cle_entreprise(acces.ats, acces.slug)) in deja_lus:
            continue  # le même board listé deux fois : une seule lecture par tâche
        deja_lus.add(board)
        maintenant = horloge.maintenant()
        try:
            creees, a_evaluer = _poller_un_board(
                engine,
                client,
                entreprise,
                acces,
                horloge,
                maintenant,
                fenetre,
                lectures_avant_disparition,
            )
        except Exception as erreur:  # réponse illisible, Offre incomplète… : board suivant
            logger.exception("Polling de %s en échec", entreprise.nom)
            _noter(
                engine, entreprise, acces, maintenant, erreur=f"{type(erreur).__name__} : {erreur}"
            )
            continue
        if a_evaluer:
            mettre_en_file(a_evaluer)
        nouvelles += creees
        en_file += a_evaluer
    return ResultatPolling(nouvelles=nouvelles, en_file=en_file)


def _poller_un_board(
    engine: Engine,
    client: Client,
    entreprise: EntrepriseCible,
    acces: AccesAts,
    horloge: Horloge,
    maintenant: datetime,
    fenetre: timedelta,
    lectures_avant_disparition: int,
) -> tuple[list[int], list[int]]:
    """Lit un board, enregistre ses nouvelles Offres, suit leur présence (disparitions) et note le
    polling ; renvoie les Offres créées et, parmi elles, celles à mettre en file."""
    premier_passage = _premier_passage(engine, acces)
    client_du_board = _ClientDuBoard(client, _etag(engine, acces))
    try:
        offres = _adaptateur(acces, client_du_board).lister(acces.slug, entreprise=entreprise.nom)
    except _BoardInchange:
        _noter(engine, entreprise, acces, maintenant, erreur=None)
        return [], []
    except BoardInconnu as erreur:
        if acces.ats != "smartrecruiters":
            _noter(engine, entreprise, acces, maintenant, erreur=str(erreur), cassee=True)
            return [], []
        # Chez SmartRecruiters, un board vide répond comme un slug inconnu : l'identité a
        # été vérifiée à l'ajout, c'est donc un board vide (suspect s'il le reste 90 jours).
        # Vide en France seulement, il publie ailleurs : le compte vit, il n'est pas suspect.
        offres = []
        if SmartRecruiters(client).publie(acces.slug):
            _noter(engine, entreprise, acces, maintenant, erreur=None, cassee=False, vide=False)
            return [], []
    except ErreurAts as erreur:  # panne passagère : l'entreprise n'est pas cassée pour autant
        logger.warning("Polling de %s : %s", entreprise.nom, erreur)
        _noter(engine, entreprise, acces, maintenant, erreur=str(erreur))
        return [], []
    creees = _enregistrer_nouvelles(
        engine, acces.ats, offres, maintenant, fenetre, premier_passage=premier_passage
    )
    if offres:  # un board vide ne compte jamais comme une absence
        _suivre_presence(engine, acces, offres, horloge, lectures_avant_disparition)
    _noter(
        engine,
        entreprise,
        acces,
        maintenant,
        erreur=None,
        cassee=False,
        etag=client_du_board.etag,
        vide=not offres,
    )
    return [i for i, _ in creees], [i for i, motif in creees if motif is None]


def _suivre_presence(
    engine: Engine,
    acces: AccesAts,
    offres: Sequence[OffreAts],
    horloge: Horloge,
    lectures_avant_disparition: int,
) -> None:
    """Après une lecture réussie et non vide du board : les Offres qui y figurent sont présentes
    (compteur à zéro, plus disparues) ; celles que le board listait déjà (compteur renseigné) et
    qui n'y sont plus comptent une lecture sans l'Offre, et deviennent disparues au seuil. Une Offre
    jamais listée par ce board (collée à la main, hors du filtre de l'API) n'est jamais comptée
    absente. Une Offre déjà disparue n'est plus touchée ; celle qui réapparaît rend caduque la
    Suggestion d'abandon encore en attente de sa disparition. Les Offres disparues du board
    donnent, pour leur Candidature en préparation ou prête, une Suggestion d'abandon."""
    maintenant = horloge.maintenant().astimezone(UTC)
    board = cle_entreprise(acces.ats, acces.slug)
    presentes = {o.cle_ats for o in offres}
    with Session(engine) as session, session.begin():
        du_board = session.scalars(
            select(OffreCanonique).where(
                OffreCanonique.cle_ats.startswith(f"{board}:", autoescape=True),
                or_(
                    OffreCanonique.cle_ats.in_(presentes),
                    OffreCanonique.lectures_sans_offre.is_not(None),
                ),
            )
        ).all()
        revenues = [o.id for o in du_board if o.cle_ats in presentes and o.disparue_le]
        rendre_caduques_abandons(session, revenues, horloge)
        for offre in du_board:
            if offre.cle_ats in presentes:
                offre.lectures_sans_offre = 0
                offre.disparue_le = offre.disparue_de = None
            elif offre.disparue_le is None:
                offre.lectures_sans_offre = (offre.lectures_sans_offre or 0) + 1
                if offre.lectures_sans_offre >= lectures_avant_disparition:
                    offre.disparue_le, offre.disparue_de = maintenant, board
        suggerer_abandons(session, [o.id for o in du_board if o.disparue_le], horloge)


def _premier_passage(engine: Engine, acces: AccesAts) -> bool:
    """Vrai si le board n'a jamais été lu avec succès."""
    with Session(engine) as session:
        etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
        return etat is None or etat.premiere_lecture_le is None


def _motif_d_ecart(offre: OffreAts, vue_le: datetime, *, premier_passage: bool) -> str | None:
    """Pourquoi l'Offre n'ira pas au Pré-tri, ou `None` si elle y va."""
    if lieu_hors_france(offre.lieu):
        return "hors France"
    if premier_passage:
        if offre.publiee_le is None:
            return "sans date au premier passage"
        if vue_le - offre.publiee_le > DELAI_PREMIER_PASSAGE:
            return "publiée avant le premier passage"
    return None


DELAI_AJOUT_EN_SUSPENS = timedelta(hours=1)
"""Un ajout automatique noté mais absent du fichier après ce délai n'a pas été commité."""


def _synchroniser(
    engine: Engine, entreprises: Sequence[EntrepriseCible], maintenant: datetime
) -> None:
    """Accorde les états au fichier, sans jamais toucher au fichier : une entreprise qui en a
    disparu (retirée à la main, ou renommée) n'est plus présente, ne compte plus comme cassée, et
    est notée retirée pour que l'ajout automatique ne la remette pas ; une entreprise remise à la
    main redevient présente. Un ajout automatique jamais arrivé au fichier est oublié."""
    au_fichier = {
        cle_entreprise(e.acces.ats, e.acces.slug)
        for e in entreprises
        if isinstance(e.acces, AccesAts)
    }
    maintenant = maintenant.astimezone(UTC)
    _remplacer_alias(engine, entreprises)
    with Session(engine) as session, session.begin():
        for etat in session.scalars(select(EtatEntrepriseCible)):
            if etat.cle in au_fichier:
                etat.presente, etat.retiree_le = True, None
            elif etat.presente:
                etat.presente, etat.cassee = False, False
                etat.retiree_le = etat.retiree_le or maintenant
            elif (
                etat.ajoutee_le is not None
                and etat.retiree_le is None
                and maintenant - en_utc(etat.ajoutee_le) >= DELAI_AJOUT_EN_SUSPENS
            ):
                session.delete(etat)


def actualiser_alias(depot: Depot, engine: Engine) -> None:
    """Relit `entreprises_cibles.yaml` et en copie les alias en base, pour la déduplication des
    alertes, qui n'a pas le Dépôt : appelée avant chaque lecture des alertes (le polling les
    copie aussi). Dépôt injoignable : les alias du dernier chargement restent."""
    try:
        entreprises = depot.entreprises_cibles()
    except Exception:
        logger.warning("Alias d'Entreprise cible non relus : Dépôt injoignable", exc_info=True)
        return
    _remplacer_alias(engine, entreprises)


def _remplacer_alias(engine: Engine, entreprises: Sequence[EntrepriseCible]) -> None:
    """Les alias de toutes les Entreprises cibles (site carrière compris) remplacent ceux de la
    base : la déduplication voit le fichier tel qu'il était à son dernier chargement. Chaque nom
    y figure aussi comme son propre alias : un alias qui est le nom d'une autre Entreprise cible
    se reconnaît, et est ignoré."""
    alias = {(a, e.nom) for e in entreprises for a in (e.nom, *e.alias)}
    with Session(engine) as session, session.begin():
        session.execute(delete(AliasEntrepriseCible))
        session.add_all(AliasEntrepriseCible(alias=a, nom=nom) for a, nom in sorted(alias))


class _BoardInchange(Exception):
    """L'ATS répond 304 : le board n'a pas changé depuis le dernier polling."""


class _ClientDuBoard:
    """Le client d'un polling de board : la première requête (le board, ou sa première page) est
    conditionnelle à l'ETag connu, et son ETag est retenu ; les suivantes (pages, détail des
    Offres) ne le sont pas.

    Limite : chez SmartRecruiters, l'ETag ne couvre que la première page de la liste (100 Offres,
    filtrées par pays). Une Offre ajoutée ou retirée change son `totalFound`, donc son ETag ; un
    changement dans le détail d'une Offre déjà publiée passe inaperçu."""

    def __init__(self, client: Client, etag: str | None) -> None:
        self._client = client
        self._etag_connu = etag
        self._premiere = True
        self.etag: str | None = None
        """L'ETag de la réponse du board, à envoyer au polling suivant."""

    def get(self, ats: str, url: str, *, etag: str | None = None) -> Reponse:
        if not self._premiere:
            return self._client.get(ats, url, etag=etag)
        self._premiere = False
        reponse = self._client.get(ats, url, etag=self._etag_connu)
        if reponse.statut == 304:
            raise _BoardInchange(url)
        self.etag = reponse.entete("etag")
        return reponse


def cle_entreprise(ats: str, slug: str) -> str:
    """La clé de l'état technique d'une Entreprise cible : `<ats>:<slug>`, slug en minuscules."""
    return f"{ats}:{slug.lower()}"


def _etag(engine: Engine, acces: AccesAts) -> str | None:
    with Session(engine) as session:
        etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
        return etat.etag if etat else None


def _noter(
    engine: Engine,
    entreprise: EntrepriseCible,
    acces: AccesAts,
    maintenant: datetime,
    *,
    erreur: str | None,
    cassee: bool | None = None,
    etag: str | None = None,
    vide: bool | None = None,
) -> None:
    """Note le polling ; `cassee`, `etag` et `vide` absents (le board n'a pas été lu) laissent
    ce qu'ils décrivent tel qu'il était."""
    maintenant = maintenant.astimezone(UTC)  # SQLite garde l'heure sans son fuseau
    with Session(engine) as session, session.begin():
        etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
        if etat is None:
            etat = EtatEntrepriseCible(
                cle=cle_entreprise(acces.ats, acces.slug),
                ats=acces.ats,
                slug=acces.slug,
                cassee=False,
                presente=True,
                suivie_depuis=maintenant,
            )
            session.add(etat)
        etat.nom = entreprise.nom
        etat.presente = True
        etat.dernier_polling_le = maintenant
        etat.erreur = erreur
        if cassee is not None:
            etat.cassee = cassee
        if cassee is False and etat.premiere_lecture_le is None:  # le board a été lu
            etat.premiere_lecture_le = maintenant
        if etag is not None:
            etat.etag = etag
        if vide is not None:
            etat.board_vide_depuis = (etat.board_vide_depuis or maintenant) if vide else None


def _adaptateur(acces: AccesAts, client: Client) -> Ats:
    if acces.ats == "lever":
        return Lever(client, regions=(acces.instance or "us",))
    return registre_ats(client)[acces.ats]


def _jour(instant: datetime | None) -> date | None:
    """Le jour de publication annoncé par l'ATS, à Paris."""
    return instant.astimezone(PARIS).date() if instant else None  # toujours avec fuseau (lire_date)


def _completer_les_dates_de_publication(
    session: Session, ats: str, offres: Sequence[OffreAts], connues: set[str | None]
) -> None:
    """La date de publication annoncée par l'ATS, posée sur les Apparitions des Offres déjà
    connues qui n'en avaient pas (enregistrées avant la colonne, ou publiées sans date alors)."""
    jours = {
        o.cle_ats: jour
        for o in offres
        if o.cle_ats in connues and (jour := _jour(o.premiere_publication_le))
    }
    if not jours:
        return
    sans_date = session.execute(
        select(Apparition, OffreCanonique.cle_ats)
        .join(OffreCanonique, Apparition.offre_id == OffreCanonique.id)
        .where(
            OffreCanonique.cle_ats.in_(jours),
            Apparition.source == ats,
            Apparition.publiee_le.is_(None),
        )
    )
    for apparition, cle_ats in sans_date:
        apparition.publiee_le = jours[cle_ats]


def _enregistrer_nouvelles(
    engine: Engine,
    ats: str,
    offres: Sequence[OffreAts],
    vue_le: datetime,
    fenetre: timedelta,
    *,
    premier_passage: bool,
) -> list[tuple[int, str | None]]:
    """Enregistre les Offres dont la clé ATS est inconnue ; renvoie les Offres canoniques créées
    (une Offre déjà vue ailleurs, rattachée par la déduplication, n'est pas nouvelle), chacune
    avec son motif d'écart du Pré-tri, ou `None`."""
    creees: list[tuple[int, str | None]] = []
    with Session(engine) as session, session.begin():
        connues = set(
            session.scalars(
                select(OffreCanonique.cle_ats).where(
                    OffreCanonique.cle_ats.in_([o.cle_ats for o in offres])
                )
            )
        )
        if connues:
            # Toujours publiées : la fenêtre de la clé floue court depuis leur dernière vue.
            session.execute(
                update(OffreCanonique)
                .where(
                    OffreCanonique.cle_ats.in_(connues),
                    OffreCanonique.derniere_vue_le < vue_le,
                )
                .values(derniere_vue_le=vue_le)
            )
            _completer_les_dates_de_publication(session, ats, offres, connues)
        for offre in offres:
            if offre.cle_ats in connues:
                continue
            resultat = enregistrer_offre(
                session,
                vue_le=vue_le,
                source=ats,
                entreprise=offre.entreprise,
                titre=offre.intitule,
                ville=extraire_ville(offre.lieu) or "",
                url=offre.url_candidature,
                texte=offre.texte,
                collectes=offre.champs,
                cle_ats=offre.cle_ats,
                fenetre=fenetre,
                publiee_le=_jour(offre.premiere_publication_le),
            )
            if resultat.creee:
                motif = _motif_d_ecart(offre, vue_le, premier_passage=premier_passage)
                resultat.offre.ecartee_du_pre_tri = motif
                creees.append((resultat.offre.id, motif))
    return creees
