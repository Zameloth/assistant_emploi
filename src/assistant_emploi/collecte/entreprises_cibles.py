"""L'Entreprise cible que révèle le lien d'une Offre, et son retrait d'un geste.

Il n'y a jamais de retrait automatique : seul le geste de l'utilisateur sur la fiche de l'Offre (ou
sa main dans `entreprises_cibles.yaml`) retire une Entreprise cible. L'ajout automatique, qui dépend
aussi de l'Adéquation, est dans `assistant_emploi.worker.entreprises_cibles`.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import get_args
from urllib.parse import urlparse

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import EtatEntrepriseCible, OffreCanonique
from assistant_emploi.collecte.polling import cle_entreprise
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.depot.fichiers import AccesAts
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge

ATS_SUPPORTES = frozenset(get_args(AccesAts.model_fields["ats"].annotation))
"""Les ATS dont le polling sait lire le board."""


def retirer_entreprise_de_l_offre(
    depot: Depot, engine: Engine, offre_id: int, horloge: Horloge
) -> bool:
    """Le geste « Retirer des Entreprises cibles » sur la fiche de l'Offre : retire de
    `entreprises_cibles.yaml`, en un commit, l'entreprise que son lien révèle. Faux si l'Offre ne
    révèle aucune Entreprise cible.

    Le retrait est noté avant le commit, pour qu'un ajout automatique concurrent ne la remette
    pas ; il est annulé si le commit n'a pas lieu.
    """
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        entreprise, urls = offre.entreprise, offre.urls
    acces = premier_acces(urls)
    if acces is None:
        return False
    with Session(engine) as session, session.begin():
        etat = etat_de(session, acces, entreprise, horloge)
        avant = etat.retiree_le
        etat.retiree_le = horloge.maintenant().astimezone(UTC)
    try:
        retiree = depot.retirer_entreprise_cible(acces.ats, acces.slug)
    except BaseException:
        _annuler_le_retrait(engine, acces, avant)
        raise
    if not retiree:
        _annuler_le_retrait(engine, acces, avant)
        return False
    with Session(engine) as session, session.begin():
        etat = etat_de(session, acces, entreprise, horloge)
        etat.presente = False
        etat.cassee = False
    return True


def _annuler_le_retrait(engine: Engine, acces: AccesAts, avant: datetime | None) -> None:
    with Session(engine) as session, session.begin():
        etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
        if etat is not None:
            etat.retiree_le = avant


def entreprise_cible_de_l_offre(session: Session, offre_id: int) -> str | None:
    """Le nom de l'Entreprise cible que le lien de l'Offre révèle, si elle est au fichier d'après
    le dernier polling et que l'utilisateur ne l'a pas retirée. Lu en base : la fiche n'attend pas
    le service Dépôt."""
    offre = session.get_one(OffreCanonique, offre_id)
    acces = premier_acces(offre.urls)
    if acces is None:
        return None
    etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
    if etat is None or not etat.presente or etat.retiree_le is not None:
        return None
    return etat.nom


def etat_de(
    session: Session, acces: AccesAts, entreprise: str, horloge: Horloge
) -> EtatEntrepriseCible:
    """L'état technique de l'Entreprise cible, créé s'il n'existe pas encore."""
    cle = cle_entreprise(acces.ats, acces.slug)
    etat = session.get(EtatEntrepriseCible, cle)
    if etat is None:
        etat = EtatEntrepriseCible(
            cle=cle,
            nom=entreprise,
            ats=acces.ats,
            slug=acces.slug,
            cassee=False,
            presente=False,
            suivie_depuis=horloge.maintenant().astimezone(UTC),
        )
        session.add(etat)
    return etat


def premier_acces(urls: Sequence[str]) -> AccesAts | None:
    """L'accès ATS que révèle le premier lien d'un ATS supporté."""
    return next((a for a in (_acces(url) for url in urls) if a is not None), None)


def _acces(url: str) -> AccesAts | None:
    reference = analyser_url(url)
    if reference is None or reference.slug is None or reference.source not in ATS_SUPPORTES:
        return None
    instance = None
    if reference.source == "lever" and urlparse(url).hostname == "jobs.eu.lever.co":
        instance = "eu"  # l'Offre est publiée par l'instance UE de Lever
    return AccesAts.model_validate(
        {"ats": reference.source, "slug": reference.slug, "instance": instance}
    )
