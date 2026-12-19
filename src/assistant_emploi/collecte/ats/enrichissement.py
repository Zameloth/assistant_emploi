"""Enrichissement par lien : une Offre dont l'URL révèle un ATS supporté reçoit son texte complet.

Il vaut pour toute Offre, qu'elle vienne d'une Entreprise cible ou d'un email d'alerte.

L'enrichissement se fait en deux temps, pour ne pas tenir une transaction ouverte pendant un
appel HTTP : `recuperer_par_lien` (réseau, sans base) puis `appliquer_enrichissement` (base,
sans réseau). `enrichir_par_lien` les enchaîne et n'écrit en session qu'une fois l'ATS interrogé.
"""

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.port import Ats, AtsParLien, OffreAts
from assistant_emploi.collecte.ats.texte import extraire_ville
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.collecte.url import analyser_url, normaliser_url
from assistant_emploi.collecte.vocabulaire import ChampsCollectes

RegistreAts = Mapping[str, Ats | AtsParLien]
"""Les ATS de l'enrichissement par lien, par nom ; Workday CXS y est un `AtsParLien`."""


def recuperer_par_lien(
    url: str, registre: RegistreAts, *, entreprise: str | None = None
) -> OffreAts | None:
    """L'Offre que l'ATS publie pour cette URL ; `None` si l'URL ne révèle pas un ATS du `registre`
    ou si l'ATS ne connaît plus l'Offre. Les erreurs de l'ATS (`ErreurAts`) remontent."""
    reference = analyser_url(url)
    if reference is None or reference.cle_ats is None or reference.source not in registre:
        return None
    ats = registre[reference.source]
    if not hasattr(ats, "recuperer"):
        return ats.recuperer_lien(url, entreprise=entreprise)
    return ats.recuperer(reference.slug, reference.id_offre, entreprise=entreprise)


def completer_offre(
    offre: OffreCanonique,
    apparition: Apparition,
    *,
    texte: str | None,
    lieu: str | None,
    champs: ChampsCollectes,
) -> None:
    """Pose le texte lu sur l'Apparition et reprend la ville et les champs (contrat, télétravail)
    qui manquaient à l'Offre ; une valeur connue n'est jamais écrasée. Commun à l'ATS et aux
    pages des Sources (LinkedIn)."""
    apparition.texte = texte
    apparition.texte_partiel = False  # un texte d'ATS ou de page est complet
    if not offre.ville and (ville := extraire_ville(lieu or "")):
        offre.ville = ville
    offre.completer_champs(champs)


def appliquer_enrichissement(
    session: Session, offre: OffreCanonique, url: str, trouvee: OffreAts, *, vue_le: datetime
) -> Apparition:
    """Pose le texte complet sur l'Apparition de l'ATS de `url` (créée si l'Offre n'avait été vue
    qu'ailleurs, réutilisée sinon) et reprend la ville, le contrat et le télétravail qui manquaient
    (la ville seulement si elle n'est pas ambiguë ; une valeur connue n'est jamais écrasée)."""
    reference = analyser_url(url)
    assert reference is not None  # `trouvee` vient de cette URL
    apparition = next(
        (
            a
            for a in offre.apparitions
            if a.source == reference.source
            and a.url
            and (autre := analyser_url(a.url)) is not None
            and autre.cle_ats == reference.cle_ats
        ),
        None,
    )
    if apparition is None:
        apparition = Apparition(
            offre=offre,
            source=reference.source,
            url=url,
            url_normalisee=normaliser_url(url),
            vue_le=en_utc(vue_le),
        )
        session.add(apparition)
    completer_offre(
        offre, apparition, texte=trouvee.texte, lieu=trouvee.lieu, champs=trouvee.champs
    )
    session.flush()
    return apparition


def enrichir_par_lien(
    session: Session,
    offre: OffreCanonique,
    registre: RegistreAts,
    *,
    vue_le: datetime,
) -> OffreAts | None:
    """Interroge l'ATS de la première Apparition dont l'URL en révèle un supporté.

    Renvoie l'`OffreAts` complète (contrat, télétravail et langue pour l'appelant), ou `None`.
    Idempotent : une seconde passe met à jour la même Apparition. Les `ErreurAts` remontent
    sans que rien ait été écrit.
    """
    urls = [a.url for a in offre.apparitions if a.url]
    for url in urls:
        trouvee = recuperer_par_lien(url, registre, entreprise=offre.entreprise)
        if trouvee is not None:
            appliquer_enrichissement(session, offre, url, trouvee, vue_le=vue_le)
            return trouvee
    return None
