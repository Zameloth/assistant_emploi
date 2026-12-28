"""Reconstruction du cache des Candidatures depuis les `suivi.yaml` modifiés du Dépôt emploi."""

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import Engine, delete, or_, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.url import analyser_url, normaliser_url
from assistant_emploi.depot.fichiers import DepotFileError, SuiviCandidature
from assistant_emploi.depot.port import CANDIDATURES, CandidatureInconnue, CommitInconnu, Depot
from assistant_emploi.suivi.etats import EtatCandidature
from assistant_emploi.suivi.models import CandidatureEnCache, CurseurCache

logger = logging.getLogger(__name__)

_SUIVI = re.compile(rf"{re.escape(CANDIDATURES)}/(?P<dossier>[^/]+)/suivi\.yaml")


VERSION_CACHE = 2
"""À augmenter quand `inscrire` tire une donnée de plus du `suivi.yaml` : le cache rempli par un
code plus ancien est alors relu en entier."""


@dataclass(frozen=True)
class CandidatureResumee:
    """Le résumé d'une Candidature tel que le cache le connaît (Adéquation, Digest, app)."""

    dossier: str
    etat: EtatCandidature
    entreprise: str
    intitule: str
    url: str | None
    offre_id: int | None
    creee_le: date | None
    envoyee_le: date | None
    source_envoi: str | None
    importee: bool


def mettre_a_jour_cache(depot: Depot, engine: Engine) -> int:
    """Reconstruit la ligne de chaque Candidature dont le `suivi.yaml` a changé depuis le
    dernier passage ; tout est relu au premier passage, si l'historique a été réécrit ou si le
    cache vient d'un code plus ancien (`VERSION_CACHE`).
    Un `suivi.yaml` invalide est journalisé et ignoré. Renvoie le nombre de Candidatures
    relues."""
    with Session(engine) as session, session.begin():
        return _mettre_a_jour(session, depot)


def reconstruire_cache(depot: Depot, engine: Engine) -> int:
    """Vide le cache et relit tous les `suivi.yaml`, en une transaction : le cache se déduit
    entièrement du Dépôt emploi, rattachement aux Offres compris."""
    with Session(engine) as session, session.begin():
        session.execute(delete(CandidatureEnCache))
        session.execute(delete(CurseurCache))
        return _mettre_a_jour(session, depot)


def _mettre_a_jour(session: Session, depot: Depot) -> int:
    curseur = session.scalar(select(CurseurCache))
    try:
        modifications = depot.modifications_depuis(curseur.commit if curseur else None)
    except CommitInconnu:
        logger.warning("Cache des Candidatures : historique réécrit, reconstruction complète")
        modifications = depot.modifications_depuis(None)
    chemins = modifications.chemins
    if curseur and curseur.version != VERSION_CACHE:
        # Tout est relu ; les suppressions, elles, ne se voient que depuis le curseur.
        chemins = depot.modifications_depuis(None).chemins
    a_relire = _dossiers(chemins)
    for dossier in _dossiers(modifications.supprimes) - a_relire:
        session.execute(delete(CandidatureEnCache).where(CandidatureEnCache.dossier == dossier))
    relues = 0
    for dossier in sorted(a_relire):
        try:
            suivi = depot.suivi(dossier)
        except (DepotFileError, CandidatureInconnue) as erreur:
            # Un fichier faux n'arrête pas les autres ; il sera relu à sa prochaine modification.
            logger.error("Cache des Candidatures : %s ignoré (%s)", dossier, erreur)
            continue
        inscrire(session, dossier, suivi)
        relues += 1
    session.execute(delete(CurseurCache))
    session.add(CurseurCache(commit=modifications.tete, version=VERSION_CACHE))
    return relues


def _dossiers(chemins: list[str]) -> set[str]:
    return {m["dossier"] for c in chemins if (m := _SUIVI.fullmatch(c))}


def _jour(moment: date | datetime) -> date:
    return moment.date() if isinstance(moment, datetime) else moment


def inscrire(
    session: Session, dossier: str, suivi: SuiviCandidature, *, offre_id: int | None = None
) -> None:
    """Met à jour (ou crée) la ligne de la Candidature depuis son `suivi.yaml`.

    Le rattachement à l'Offre se déduit de l'URL de l'annonce, rapprochée comme le fait la
    déduplication (URL normalisée, clé ATS). Sans URL reconnue, `offre_id` (l'Offre de « Je
    postule ») ou le rattachement déjà connu sont gardés. Une Offre déjà rattachée à un autre
    dossier ne l'est pas une seconde fois : une Candidature par Offre.
    """
    ligne = session.get(CandidatureEnCache, dossier) or CandidatureEnCache(dossier=dossier)
    url = str(suivi.offre.url) if suivi.offre.url else None
    rattachee = _offre_de_l_url(session, url) if url else None
    rattachee = rattachee or offre_id or ligne.offre_id
    if rattachee is not None and _rattachee_ailleurs(session, rattachee, dossier):
        logger.warning(
            "Cache des Candidatures : %s vise une Offre déjà candidatée, non rattaché", dossier
        )
        rattachee = None
    ligne.offre_id = rattachee
    ligne.etat = suivi.etat
    ligne.entreprise = suivi.offre.entreprise
    ligne.entreprise_normalisee = normaliser_entreprise(suivi.offre.entreprise)
    ligne.intitule = suivi.offre.intitule
    ligne.url = url
    ligne.creee_le = _jour(suivi.evenements[0].date) if suivi.evenements else None
    ligne.envoyee_le = suivi.envoi.date if suivi.envoi else None
    ligne.source_envoi = suivi.envoi.source if suivi.envoi else None
    ligne.importee = "importee" in suivi.drapeaux
    session.add(ligne)


def historique_entreprise(session: Session, entreprise: str) -> list[CandidatureResumee]:
    """Les Candidatures chez cette entreprise, des plus anciennes aux plus récentes, pour
    l'Adéquation et le Digest (« déjà candidaté chez X, sans réponse, le … »). Le nom est
    comparé normalisé (casse, accents, forme juridique). Une entreprise inconnue (Offre France
    Travail sans entreprise) n'a pas d'historique : son nom vide ne la rapproche de rien."""
    nom = normaliser_entreprise(entreprise)
    if not nom:
        return []
    lignes = session.scalars(
        select(CandidatureEnCache)
        .where(CandidatureEnCache.entreprise_normalisee == nom)
        .order_by(CandidatureEnCache.creee_le, CandidatureEnCache.dossier)
    )
    return [_candidature(ligne) for ligne in lignes]


def lire_candidature(session: Session, dossier: str) -> CandidatureResumee | None:
    ligne = session.get(CandidatureEnCache, dossier)
    return _candidature(ligne) if ligne else None


def lister_candidatures(session: Session) -> list[CandidatureResumee]:
    """Toutes les Candidatures du cache, des plus récentes aux plus anciennes : le pipeline."""
    lignes = session.scalars(
        select(CandidatureEnCache).order_by(
            CandidatureEnCache.creee_le.desc(), CandidatureEnCache.dossier
        )
    )
    return [_candidature(ligne) for ligne in lignes]


def candidatures_en_attente(session: Session) -> list[CandidatureResumee]:
    """Les Candidatures en préparation ou prêtes, pas encore envoyées, des plus anciennes aux
    plus récentes ; un module peut en tirer une ligne complémentaire du Digest."""
    lignes = session.scalars(
        select(CandidatureEnCache)
        .where(CandidatureEnCache.etat.in_(("en_preparation", "prete")))
        .order_by(CandidatureEnCache.creee_le, CandidatureEnCache.dossier)
    )
    return [_candidature(ligne) for ligne in lignes]


def _candidature(ligne: CandidatureEnCache) -> CandidatureResumee:
    return CandidatureResumee(
        dossier=ligne.dossier,
        etat=ligne.etat,
        entreprise=ligne.entreprise,
        intitule=ligne.intitule,
        url=ligne.url,
        offre_id=ligne.offre_id,
        creee_le=ligne.creee_le,
        envoyee_le=ligne.envoyee_le,
        source_envoi=ligne.source_envoi,
        importee=ligne.importee,
    )


def _offre_de_l_url(session: Session, url: str) -> int | None:
    reference = analyser_url(url)
    conditions = [Apparition.url_normalisee == normaliser_url(url)]
    if reference and reference.cle_ats:
        conditions.append(OffreCanonique.cle_ats == reference.cle_ats)
    if reference and reference.cle_source:
        # La même Offre d'une Source sous une autre forme d'URL (langue, schéma, casse).
        conditions.append(Apparition.cle_source == reference.cle_source)
    return session.scalar(
        select(OffreCanonique.id)
        .outerjoin(Apparition)
        .where(or_(*conditions))
        .order_by(OffreCanonique.id)
        .limit(1)
    )


def _rattachee_ailleurs(session: Session, offre_id: int, dossier: str) -> bool:
    return (
        session.scalar(
            select(CandidatureEnCache.dossier).where(
                CandidatureEnCache.offre_id == offre_id, CandidatureEnCache.dossier != dossier
            )
        )
        is not None
    )
