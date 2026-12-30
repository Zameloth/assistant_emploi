"""« Lire cette Offre » (#128) : l'Offre de l'onglet affiché, quand son texte complet manque, et la
pose du texte que l'extension y a lu, sur un geste de l'utilisateur.

L'extension ne fait que prélever dans le DOM affiché : les blocs JSON-LD et le HTML du bloc de
description. Ils sont lus ici, par les règles de `collecte.page`, comme une page du worker."""

from collections.abc import Sequence
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.enrichissement import completer_offre
from assistant_emploi.collecte.extraction import OffreExtraite
from assistant_emploi.collecte.linkedin_texte import SOURCE as LINKEDIN
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.page import lire_extrait_de_page
from assistant_emploi.collecte.url import (
    analyser_url_ou_rien,
    normaliser_url,
)


class PageSansDescription(ValueError):
    """La page lue n'a ni JSON-LD `JobPosting` avec sa description, ni bloc de description."""


def apparition_de_l_onglet(session: Session, url: str) -> Apparition | None:
    """L'Apparition dont `url` est la page : même Offre chez la Source ou l'ATS, sinon même adresse
    aux paramètres de suivi près. La plus récente s'il y en a plusieurs."""
    try:
        if urlsplit(url).scheme.lower() not in {"http", "https"}:
            return None
        normalisee = normaliser_url(url)
    except ValueError:  # adresse mal formée
        return None
    reference = analyser_url_ou_rien(url)
    cle_ats = reference.cle_ats if reference else None
    cle_source = reference.cle_source if reference else None
    memes = [Apparition.url_normalisee == normalisee]
    if cle_source:
        memes.append(Apparition.cle_source == cle_source)
    if cle_ats:
        memes.append(OffreCanonique.cle_ats == cle_ats)
    candidates = session.scalars(
        select(Apparition)
        .join(Apparition.offre)
        .where(or_(*memes), Apparition.url.is_not(None))
        .order_by(Apparition.id.desc())
    )
    for apparition in candidates:
        if cle_ats is None or apparition.url_normalisee == normalisee:
            return apparition
        # La clé d'ATS est celle de l'Offre, que ses Apparitions d'ailleurs partagent.
        autre = analyser_url_ou_rien(apparition.url or "")
        if autre is not None and autre.cle_ats == cle_ats:
            return apparition
    return None


def texte_complet_manquant(offre: OffreCanonique) -> bool:
    """L'Offre n'a aucun texte, ou seulement un extrait d'alerte."""
    texte = offre.texte_de_l_offre
    return texte is None or texte.partiel


def url_de_l_ats(offre: OffreCanonique, url: str) -> str | None:
    """Sur une page LinkedIn, l'adresse de l'Offre chez son ATS, si elle est connue : on y lit
    l'Offre de préférence (ADR 0006). `None` sur toute autre page."""
    reference = analyser_url_ou_rien(url)
    if reference is None or reference.source != LINKEDIN:
        return None
    return next(
        (u for u in offre.urls if (r := analyser_url_ou_rien(u)) is not None and r.cle_ats),
        None,
    )


def poser_le_texte_de_l_onglet(
    apparition: Apparition,
    *,
    json_ld: Sequence[str],
    description: str | None,
    quand: datetime | None,
) -> None:
    """Pose le texte lu sur l'Apparition et comble la ville et le contrat inconnus. Lève
    `PageSansDescription`, sans rien changer.

    `quand` est vide pour une Offre à ne pas réévaluer : une lecture datée après l'Adéquation la
    ferait reprendre par les rattrapages de nuit (#105, #112)."""
    poser_la_lecture(apparition, lire_la_page(json_ld, description), quand)


def lire_la_page(json_ld: Sequence[str], description: str | None) -> OffreExtraite:
    """L'Offre lue dans la page, avec son texte ; lève `PageSansDescription`."""
    lue = lire_extrait_de_page(json_ld, description)
    if lue.texte is None:
        raise PageSansDescription(
            "Aucune description d'Offre reconnue sur cette page (ni données JobPosting, "
            "ni bloc de description)."
        )
    return lue


def poser_la_lecture(apparition: Apparition, lue: OffreExtraite, quand: datetime | None) -> None:
    apparition.texte_lu_le = quand
    completer_offre(
        apparition.offre, apparition, texte=lue.texte, lieu=lue.ville, champs=lue.champs
    )
