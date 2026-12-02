"""Enrichissement par lien : une Offre dont l'URL révèle un ATS supporté reçoit son texte complet.

Il vaut pour toute Offre, qu'elle vienne d'une Entreprise cible ou d'un email d'alerte.
"""

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.modele import Ats, OffreAts
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.url import analyser_url, normaliser_url


def enrichir_par_lien(
    session: Session,
    offre: OffreCanonique,
    registre: Mapping[str, Ats],
    *,
    vue_le: datetime,
) -> OffreAts | None:
    """Interroge l'ATS de la première Apparition dont l'URL en révèle un supporté.

    Renvoie l'Offre de l'ATS, ou `None` si aucune URL ne révèle un ATS du `registre`, ou si
    l'ATS ne connaît plus l'Offre. L'Apparition de cet ATS reçoit le texte complet (elle est
    créée si l'Offre n'avait été vue qu'ailleurs) ; le lieu est repris s'il manquait. Les
    erreurs de l'ATS (`ErreurAts`) remontent à l'appelant, qui décide de réessayer.
    """
    for apparition in offre.apparitions:
        if not apparition.url:
            continue
        reference = analyser_url(apparition.url)
        if reference is None or reference.cle_ats is None or reference.source not in registre:
            continue
        _, slug, id_offre = reference.cle_ats.split(":", 2)
        trouvee = registre[reference.source].recuperer(slug, id_offre, entreprise=offre.entreprise)
        if trouvee is None:
            continue
        if apparition.source != reference.source:
            apparition = Apparition(
                offre=offre,
                source=reference.source,
                url=apparition.url,
                url_normalisee=normaliser_url(apparition.url),
                vue_le=vue_le,
            )
            session.add(apparition)
        apparition.texte = trouvee.texte
        if not offre.ville:
            offre.ville = trouvee.lieu
        session.flush()
        return trouvee
    return None
