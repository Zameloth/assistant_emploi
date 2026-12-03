"""Création d'une Candidature pour une Offre : une seule par Offre (#7)."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import Depot, NouvelleCandidature
from assistant_emploi.suivi.cache import Candidature, inscrire, lire_candidature
from assistant_emploi.suivi.models import CandidatureEnCache


class OffreInconnue(LookupError):
    """Aucune Offre canonique de cet identifiant."""


class CandidatureExistante(ValueError):
    """L'Offre a déjà sa Candidature."""

    def __init__(self, dossier: str) -> None:
        super().__init__(f"cette Offre a déjà sa Candidature : {dossier}")
        self.dossier = dossier


def creer_candidature(session: Session, depot: Depot, offre_id: int, jour: date) -> Candidature:
    """Crée la Candidature « en préparation » de l'Offre dans le Dépôt emploi, et l'inscrit au
    cache aussitôt, rattachée à l'Offre. Lève `OffreInconnue` ou `CandidatureExistante`.

    L'appelant valide la session."""
    offre = session.get(OffreCanonique, offre_id)
    if offre is None:
        raise OffreInconnue(offre_id)
    existante = session.scalar(
        select(CandidatureEnCache.dossier).where(CandidatureEnCache.offre_id == offre_id)
    )
    if existante is not None:
        raise CandidatureExistante(existante)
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
    # Le rattachement à l'Offre, que `suivi.yaml` ne porte pas, n'est écrit qu'ici.
    inscrire(session, dossier, depot.suivi(dossier), offre_id=offre_id)
    session.flush()
    candidature = lire_candidature(session, dossier)
    assert candidature is not None
    return candidature
