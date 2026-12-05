"""Polling des Entreprises cibles : la couverture directe.

Usage, depuis la tâche planifiée `polling_entreprises_cibles` (toutes les 2 h, de 8 h à 20 h) :

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)
    # puis l'Adéquation de chaque Offre de `resultat.nouvelles` est mise en file

Le board de chaque Entreprise cible à accès ATS de `entreprises_cibles.yaml` est lu par l'API de
son ATS ; seules les Offres que l'assistant ne connaît pas encore sont enregistrées. Aucune
transaction n'est ouverte pendant un appel à l'ATS.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, func, or_, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.ats.adaptateurs import Lever, registre_ats
from assistant_emploi.collecte.ats.client import Client, Reponse
from assistant_emploi.collecte.ats.port import Ats, BoardInconnu, ErreurAts, OffreAts
from assistant_emploi.collecte.ats.texte import extraire_ville
from assistant_emploi.collecte.models import EtatEntrepriseCible, OffreCanonique
from assistant_emploi.collecte.service import en_utc, enregistrer_offre
from assistant_emploi.depot.fichiers import AccesAts, EntrepriseCible
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge

logger = logging.getLogger(__name__)

DELAI_SUSPECT = timedelta(days=90)
"""Un board SmartRecruiters vide aussi longtemps est marqué suspect."""
DELAI_SANS_OFFRE = timedelta(days=90)
"""Une Entreprise cible sans Offre passant le Pré-tri aussi longtemps est signalée."""


@dataclass(frozen=True)
class ResultatPolling:
    nouvelles: list[int]
    """Les Offres canoniques créées par ce polling, dont l'Adéquation est à mettre en file."""


def poller_entreprises_cibles(
    depot: Depot, engine: Engine, client: Client, horloge: Horloge
) -> ResultatPolling:
    """Lit le board de chaque Entreprise cible à accès ATS et enregistre ses nouvelles Offres."""
    nouvelles: list[int] = []
    for entreprise in depot.entreprises_cibles():
        acces = entreprise.acces
        if not isinstance(acces, AccesAts):
            continue  # les endpoints de site carrière ne sont pas encore lus
        maintenant = horloge.maintenant()
        client_du_board = _ClientDuBoard(client, _etag(engine, acces))
        try:
            offres = _adaptateur(acces, client_du_board).lister(
                acces.slug, entreprise=entreprise.nom
            )
        except _BoardInchange:
            _noter(engine, entreprise, acces, maintenant, erreur=None)
            continue
        except BoardInconnu as erreur:
            if acces.ats != "smartrecruiters":
                _noter(engine, entreprise, acces, maintenant, erreur=str(erreur), cassee=True)
                continue
            # Chez SmartRecruiters, un board vide répond comme un slug inconnu : l'identité a
            # été vérifiée à l'ajout, c'est donc un board vide (suspect s'il le reste 90 jours).
            offres = []
        except ErreurAts as erreur:  # panne passagère : l'entreprise n'est pas cassée pour autant
            logger.warning("Polling de %s : %s", entreprise.nom, erreur)
            _noter(engine, entreprise, acces, maintenant, erreur=str(erreur))
            continue
        nouvelles += _enregistrer_nouvelles(engine, acces.ats, offres, maintenant)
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
    return ResultatPolling(nouvelles=nouvelles)


class _BoardInchange(Exception):
    """L'ATS répond 304 : le board n'a pas changé depuis le dernier polling."""


class _ClientDuBoard:
    """Le client d'un polling de board : la première requête (le board, ou sa première page) est
    conditionnelle à l'ETag connu, et son ETag est retenu ; les suivantes (pages, détail des
    Offres) ne le sont pas."""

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


@dataclass(frozen=True)
class EtatLu:
    """L'état technique du polling d'une Entreprise cible."""

    nom: str
    ats: str
    slug: str
    dernier_polling_le: datetime | None
    erreur: str | None
    cassee: bool
    etag: str | None
    suspecte: bool
    """Un board SmartRecruiters vide depuis au moins 90 jours : le slug n'est peut-être plus
    le bon (SmartRecruiters ne répond jamais 404)."""
    signalee: bool
    """Aucune de ses Offres n'a passé le Pré-tri depuis au moins 90 jours (ou depuis que le
    polling la suit) : signalée au rapport mensuel."""


def etats_entreprises_cibles(session: Session, horloge: Horloge) -> list[EtatLu]:
    """L'état technique de chaque Entreprise cible déjà vue par le polling, par nom."""
    maintenant = horloge.maintenant()
    lignes = session.scalars(select(EtatEntrepriseCible).order_by(EtatEntrepriseCible.nom))
    return [
        EtatLu(
            nom=ligne.nom,
            ats=ligne.ats,
            slug=ligne.slug,
            dernier_polling_le=_date(ligne.dernier_polling_le),
            erreur=ligne.erreur,
            cassee=ligne.cassee,
            etag=ligne.etag,
            suspecte=ligne.ats == "smartrecruiters"
            and ligne.board_vide_depuis is not None
            and maintenant - en_utc(ligne.board_vide_depuis) >= DELAI_SUSPECT,
            signalee=maintenant - _derniere_offre_retenue(session, ligne) >= DELAI_SANS_OFFRE,
        )
        for ligne in lignes
    ]


def _derniere_offre_retenue(session: Session, etat: EtatEntrepriseCible) -> datetime:
    """Le dernier Pré-tri passé par une Offre de son board, ou le début de son suivi."""
    derniere = session.scalar(
        select(func.max(Adequation.evaluee_le))
        .join(OffreCanonique, OffreCanonique.id == Adequation.offre_id)
        .where(
            OffreCanonique.cle_ats.startswith(f"{etat.cle}:", autoescape=True),
            or_(Adequation.etape_elimination.is_(None), Adequation.etape_elimination != "pre_tri"),
        )
    )
    return max(
        en_utc(etat.suivie_depuis), en_utc(derniere) if derniere else en_utc(etat.suivie_depuis)
    )


def compter_entreprises_cassees(session: Session) -> int:
    """Le nombre d'Entreprises cibles « cassées » (board en 404) : une métrique d'alerte."""
    return (
        session.scalar(
            select(func.count())
            .select_from(EtatEntrepriseCible)
            .where(EtatEntrepriseCible.cassee.is_(True))
        )
        or 0
    )


def cle_entreprise(ats: str, slug: str) -> str:
    """La clé de l'état technique d'une Entreprise cible : `<ats>:<slug>`, slug en minuscules."""
    return f"{ats}:{slug.lower()}"


def _etag(engine: Engine, acces: AccesAts) -> str | None:
    with Session(engine) as session:
        etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
        return etat.etag if etat else None


def _date(moment: datetime | None) -> datetime | None:
    return en_utc(moment) if moment else None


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
                suivie_depuis=maintenant,
            )
            session.add(etat)
        etat.nom = entreprise.nom
        etat.dernier_polling_le = maintenant
        etat.erreur = erreur
        if cassee is not None:
            etat.cassee = cassee
        if etag is not None:
            etat.etag = etag
        if vide is not None:
            etat.board_vide_depuis = (etat.board_vide_depuis or maintenant) if vide else None


def _adaptateur(acces: AccesAts, client: Client) -> Ats:
    if acces.ats == "lever":
        return Lever(client, regions=(acces.instance or "us",))
    return registre_ats(client)[acces.ats]


def _enregistrer_nouvelles(
    engine: Engine, ats: str, offres: Sequence[OffreAts], vue_le: datetime
) -> list[int]:
    """Enregistre les Offres dont la clé ATS est inconnue ; renvoie les Offres canoniques créées
    (une Offre déjà vue ailleurs, rattachée par la déduplication, n'est pas nouvelle)."""
    creees: list[int] = []
    with Session(engine) as session, session.begin():
        connues = set(
            session.scalars(
                select(OffreCanonique.cle_ats).where(
                    OffreCanonique.cle_ats.in_([o.cle_ats for o in offres])
                )
            )
        )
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
            )
            if resultat.creee:
                creees.append(resultat.offre.id)
    return creees
