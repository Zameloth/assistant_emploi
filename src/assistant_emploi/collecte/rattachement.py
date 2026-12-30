"""« Rattacher cette page » (#152) : la page de l'entreprise où « Postuler » a mené, inconnue,
devient une Apparition de la dernière Offre dont l'utilisateur a ouvert la page depuis l'app."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.collecte.texte_onglet import (
    apparition_de_l_onglet,
    lire_la_page,
    poser_la_lecture,
)
from assistant_emploi.collecte.url import (
    analyser_url_ou_rien,
    est_sur_une_source_refusee,
    normaliser_url,
    url_sans_identifiant_de_compte,
)
from assistant_emploi.collecte.vocabulaire import SOURCE_SITE_CARRIERE

DUREE_D_UNE_OUVERTURE = timedelta(hours=12)
"""Au-delà, l'Offre ouverte n'est plus proposée : le panneau la proposerait sur toute page
inconnue, bien après que l'utilisateur est passé à autre chose."""


class PageNonRattachable(ValueError):
    """La page n'est pas sur le web, ou est celle d'une Source refusée (#152)."""


class PageDejaConnue(ValueError):
    """La page est déjà celle d'une Offre, `offre`."""

    def __init__(self, offre: OffreCanonique) -> None:
        super().__init__("Cette page est déjà celle d'une Offre.")
        self.offre = offre


def derniere_offre_ouverte(session: Session, maintenant: datetime) -> OffreCanonique | None:
    """La dernière Offre dont l'utilisateur a ouvert la page depuis l'app, si c'est récent."""
    depuis = maintenant.astimezone(UTC) - DUREE_D_UNE_OUVERTURE
    return session.scalars(
        select(OffreCanonique)
        .where(OffreCanonique.ouverte_le >= depuis)
        .order_by(OffreCanonique.ouverte_le.desc(), OffreCanonique.id.desc())
        .limit(1)
    ).first()


def est_rattachable(url: str) -> bool:
    """Une page web, hors de LinkedIn, Indeed, HelloWork et WTTJ."""
    try:
        morceaux = urlsplit(url)
        return (
            morceaux.scheme.lower() in {"http", "https"}
            and bool(morceaux.hostname)
            and not est_sur_une_source_refusee(url)
        )
    except ValueError:  # adresse mal formée
        return False


def offre_de_la_page(session: Session, url: str) -> OffreCanonique | None:
    """L'Offre dont `url` est déjà la page : par une Apparition, ou par sa clé d'ATS (le polling la
    connaît même quand l'URL de l'Offre mène au site carrière)."""
    if (apparition := apparition_de_l_onglet(session, url)) is not None:
        return apparition.offre
    reference = analyser_url_ou_rien(url)
    if reference is None or reference.cle_ats is None:
        return None
    return session.scalars(
        select(OffreCanonique).where(OffreCanonique.cle_ats == reference.cle_ats)
    ).first()


def rattacher_la_page(
    session: Session,
    offre: OffreCanonique,
    url: str,
    *,
    json_ld: Sequence[str],
    description: str | None,
    vue_le: datetime,
    quand: datetime | None,
) -> None:
    """Ajoute à l'Offre l'Apparition de cette page, avec son texte. Lève `PageNonRattachable`,
    `PageDejaConnue` ou `PageSansDescription`, sans rien changer. `quand` : le `quand` de
    `poser_le_texte_de_l_onglet`."""
    if not est_rattachable(url):
        raise PageNonRattachable(
            "Cette page ne se rattache pas à une Offre : elle est sur LinkedIn, Indeed, "
            "HelloWork ou Welcome to the Jungle, ou hors du web."
        )
    if (connue := offre_de_la_page(session, url)) is not None:
        raise PageDejaConnue(connue)
    lue = lire_la_page(json_ld, description)
    url = url_sans_identifiant_de_compte(url)
    reference = analyser_url_ou_rien(url)
    apparition = Apparition(
        offre=offre,
        source=reference.source if reference else SOURCE_SITE_CARRIERE,
        cle_source=reference.cle_source if reference else None,
        url=url,
        url_normalisee=normaliser_url(url),
        vue_le=vue_le,
    )
    session.add(apparition)
    if offre.cle_ats is None and reference is not None:
        offre.cle_ats = reference.cle_ats
    offre.derniere_vue_le = max(en_utc(offre.derniere_vue_le), vue_le)
    poser_la_lecture(apparition, lue, quand)
