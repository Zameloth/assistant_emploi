"""Reconstruction du cache des Candidatures depuis les `suivi.yaml` modifiés du Dépôt emploi."""

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.depot.fichiers import SuiviCandidature
from assistant_emploi.depot.port import CommitInconnu, Depot
from assistant_emploi.suivi.models import CandidatureEnCache, CurseurCache

logger = logging.getLogger(__name__)

CURSEUR = "candidatures"
_SUIVI = re.compile(r"Candidatures/(?P<dossier>[^/]+)/suivi\.yaml")


@dataclass(frozen=True)
class Candidature:
    """Une Candidature telle que le cache la connaît."""

    dossier: str
    etat: str
    entreprise: str
    intitule: str
    url: str | None
    offre_id: int | None
    creee_le: date | None
    envoyee_le: date | None


def mettre_a_jour_cache(depot: Depot, engine: Engine) -> int:
    """Reconstruit la ligne de chaque Candidature dont le `suivi.yaml` a changé depuis le
    dernier passage ; tout est relu au premier passage ou si l'historique a été réécrit.
    Renvoie le nombre de Candidatures relues."""
    with Session(engine) as session, session.begin():
        curseur = session.get(CurseurCache, CURSEUR)
        try:
            modifications = depot.modifications_depuis(curseur.commit if curseur else None)
        except CommitInconnu:
            logger.warning("Cache des Candidatures : historique réécrit, reconstruction complète")
            modifications = depot.modifications_depuis(None)
        a_relire = _dossiers(modifications.chemins)
        for dossier in a_relire:
            inscrire(session, dossier, depot.suivi(dossier))
        for dossier in _dossiers(modifications.supprimes) - a_relire:
            session.execute(delete(CandidatureEnCache).where(CandidatureEnCache.dossier == dossier))
        session.merge(CurseurCache(nom=CURSEUR, commit=modifications.tete))
    return len(a_relire)


def _dossiers(chemins: list[str]) -> set[str]:
    return {m["dossier"] for c in chemins if (m := _SUIVI.fullmatch(c))}


def _jour(moment: date | datetime) -> date:
    return moment.date() if isinstance(moment, datetime) else moment


def inscrire(
    session: Session, dossier: str, suivi: SuiviCandidature, *, offre_id: int | None = None
) -> None:
    """Met à jour (ou crée) la ligne de la Candidature depuis son `suivi.yaml` ; le
    rattachement à l'Offre déjà connu est gardé."""
    ligne = session.get(CandidatureEnCache, dossier) or CandidatureEnCache(dossier=dossier)
    if offre_id is not None:
        ligne.offre_id = offre_id
    ligne.etat = suivi.etat
    ligne.entreprise = suivi.offre.entreprise
    ligne.entreprise_normalisee = normaliser_entreprise(suivi.offre.entreprise)
    ligne.intitule = suivi.offre.intitule
    ligne.url = str(suivi.offre.url) if suivi.offre.url else None
    ligne.creee_le = _jour(suivi.evenements[0].date) if suivi.evenements else None
    ligne.envoyee_le = suivi.envoi.date if suivi.envoi else None
    session.add(ligne)


def historique_entreprise(session: Session, entreprise: str) -> list[Candidature]:
    """Les Candidatures chez cette entreprise, des plus anciennes aux plus récentes, pour
    l'Adéquation et le Digest (« déjà candidaté chez X, sans réponse, le … »). Le nom est
    comparé normalisé (casse, accents, forme juridique)."""
    lignes = session.scalars(
        select(CandidatureEnCache)
        .where(CandidatureEnCache.entreprise_normalisee == normaliser_entreprise(entreprise))
        .order_by(CandidatureEnCache.creee_le, CandidatureEnCache.dossier)
    )
    return [_candidature(ligne) for ligne in lignes]


def lire_candidature(session: Session, dossier: str) -> Candidature | None:
    ligne = session.get(CandidatureEnCache, dossier)
    return _candidature(ligne) if ligne else None


def _candidature(ligne: CandidatureEnCache) -> Candidature:
    return Candidature(
        dossier=ligne.dossier,
        etat=ligne.etat,
        entreprise=ligne.entreprise,
        intitule=ligne.intitule,
        url=ligne.url,
        offre_id=ligne.offre_id,
        creee_le=ligne.creee_le,
        envoyee_le=ligne.envoyee_le,
    )
