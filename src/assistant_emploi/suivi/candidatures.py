"""Création d'une Candidature pour une Offre : une seule par Offre (#7)."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import Depot, NouvelleCandidature
from assistant_emploi.suivi.cache import CandidatureResumee, inscrire, lire_candidature
from assistant_emploi.suivi.models import CandidatureEnCache


class OffreInconnue(LookupError):
    """Aucune Offre canonique de cet identifiant."""


class CandidatureExistante(ValueError):
    """L'Offre a déjà sa Candidature."""

    def __init__(self, dossier: str) -> None:
        super().__init__(f"cette Offre a déjà sa Candidature : {dossier}")
        self.dossier = dossier


def creer_candidature(
    session: Session, depot: Depot, offre_id: int, jour: date
) -> CandidatureResumee:
    """Crée la Candidature « en préparation » de l'Offre dans le Dépôt emploi, et l'inscrit au
    cache aussitôt, rattachée à l'Offre. Lève `OffreInconnue` ou `CandidatureExistante`.

    L'Offre est verrouillée (`SELECT … FOR UPDATE`) jusqu'à la fin de la transaction : deux
    « Je postule » sur la même Offre sont sérialisés, et le second voit la Candidature du
    premier avant d'écrire dans le Dépôt. L'appelant valide ou annule la session.
    """
    offre = session.get(OffreCanonique, offre_id, with_for_update=True)
    if offre is None:
        raise OffreInconnue(offre_id)
    _verifier_aucune_candidature(session, offre_id)
    url = next((a.url for a in offre.apparitions if a.url), None)
    source = offre.apparitions[0].source if offre.apparitions else "manuel"
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule=offre.titre, entreprise=offre.entreprise, url=url, source=source
            ),
            date=jour,
        )
    )
    try:
        inscrire(session, dossier, depot.suivi(dossier), offre_id=offre_id)
        session.flush()
    except IntegrityError as erreur:
        # Une Candidature inscrite par ailleurs entre-temps (hors du verrou : worker, base
        # sans FOR UPDATE) : la contrainte unique tranche.
        raise CandidatureExistante(dossier) from erreur
    candidature = lire_candidature(session, dossier)
    assert candidature is not None
    if candidature.offre_id != offre_id:
        _verifier_aucune_candidature(session, offre_id)
    return candidature


def _verifier_aucune_candidature(session: Session, offre_id: int) -> None:
    existante = session.scalar(
        select(CandidatureEnCache.dossier).where(CandidatureEnCache.offre_id == offre_id)
    )
    if existante is not None:
        raise CandidatureExistante(existante)
