"""Ajout automatique d'une Entreprise cible, et sa ligne dans le Digest.

Usage, depuis le travail d'Adéquation du worker, une fois l'Offre évaluée :

    ajouter_entreprise_de_l_offre(depot, engine, client, offre_id, horloge)

Quand une Offre passe le Pré-tri et que son lien révèle un ATS supporté, son entreprise est
ajoutée à `entreprises_cibles.yaml` par un commit du service Dépôt ; le Digest suivant l'annonce
en une ligne (`lignes_du_digest`, enregistrée dans `SECTIONS_DIGEST`). Il n'y a jamais de retrait
automatique : seul le geste de Théo sur la fiche de l'Offre retire une Entreprise cible.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, date
from typing import get_args
from urllib.parse import urlparse

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import derniere_adequation
from assistant_emploi.collecte.ats.adaptateurs import SmartRecruiters
from assistant_emploi.collecte.ats.client import Client
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.collecte.models import EtatEntrepriseCible, OffreCanonique
from assistant_emploi.collecte.polling import cle_entreprise
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.depot.fichiers import AccesAts, EntrepriseCible
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.digest import SECTIONS_DIGEST
from assistant_emploi.notifications.models import DigestEnvoye

logger = logging.getLogger(__name__)

ATS_SUPPORTES = frozenset(get_args(AccesAts.model_fields["ats"].annotation))
"""Les ATS dont le polling sait lire le board."""


def ajouter_entreprise_de_l_offre(
    depot: Depot, engine: Engine, client: Client, offre_id: int, horloge: Horloge
) -> EntrepriseCible | None:
    """Ajoute l'entreprise de l'Offre aux Entreprises cibles si son lien révèle un ATS supporté ;
    renvoie l'Entreprise cible ajoutée, ou `None` si rien n'a été ajouté."""
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        entreprise, urls = offre.entreprise, offre.urls
        adequation = derniere_adequation(session, offre_id)
    if adequation is None or adequation.etape_elimination == "pre_tri":
        return None  # seule une Offre qui passe le Pré-tri fait une Entreprise cible
    acces = _premier_acces(urls)
    if acces is None:
        return None
    with Session(engine) as session:
        etat = session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug))
        if etat is not None and etat.retiree_le is not None:
            return None  # Théo l'a retirée : elle ne revient que s'il la remet à la main
    if acces.ats == "smartrecruiters":
        verifiee = _identite_smartrecruiters(client, urls, entreprise)
        if verifiee is None:
            return None
        entreprise = verifiee
    nouvelle = EntrepriseCible(nom=entreprise, acces=acces, ajout="automatique")
    if not depot.ajouter_entreprise_cible(nouvelle):
        return None
    with Session(engine) as session, session.begin():
        etat = _etat(session, acces, entreprise, horloge)
        etat.ajoutee_le = horloge.maintenant().astimezone(UTC)
    return nouvelle


def retirer_entreprise_de_l_offre(
    depot: Depot, engine: Engine, offre_id: int, horloge: Horloge
) -> bool:
    """Le geste « Retirer des Entreprises cibles » sur la fiche de l'Offre : retire de
    `entreprises_cibles.yaml`, en un commit, l'entreprise que son lien révèle, et note le retrait
    pour que l'ajout automatique ne la remette pas. Faux si l'Offre ne révèle aucune Entreprise
    cible."""
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        entreprise, urls = offre.entreprise, offre.urls
    acces = _premier_acces(urls)
    if acces is None or not depot.retirer_entreprise_cible(acces.ats, acces.slug):
        return False
    with Session(engine) as session, session.begin():
        etat = _etat(session, acces, entreprise, horloge)
        etat.retiree_le = horloge.maintenant().astimezone(UTC)
    return True


def entreprise_cible_de_l_offre(
    depot: Depot, session: Session, offre_id: int
) -> EntrepriseCible | None:
    """L'Entreprise cible de `entreprises_cibles.yaml` que le lien de l'Offre révèle, s'il y en
    a une (même ATS, même slug)."""
    offre = session.get_one(OffreCanonique, offre_id)
    acces = _premier_acces(offre.urls)
    if acces is None:
        return None
    return next(
        (
            e
            for e in depot.entreprises_cibles()
            if isinstance(e.acces, AccesAts)
            and cle_entreprise(e.acces.ats, e.acces.slug) == cle_entreprise(acces.ats, acces.slug)
        ),
        None,
    )


def _etat(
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
            suivie_depuis=horloge.maintenant().astimezone(UTC),
        )
        session.add(etat)
    return etat


def _identite_smartrecruiters(client: Client, urls: Sequence[str], entreprise: str) -> str | None:
    """Le nom du compte SmartRecruiters, s'il publie bien cette Offre et que c'est bien cette
    entreprise ; `None` sinon. Un slug SmartRecruiters inconnu répond comme un board vide : sans
    cette vérification, une erreur de slug passerait inaperçue."""
    reference = next(
        (r for r in map(analyser_url, urls) if r is not None and r.source == "smartrecruiters"),
        None,
    )
    if reference is None or reference.slug is None or reference.id_offre is None:
        return None
    try:
        publiee = SmartRecruiters(client).recuperer(reference.slug, reference.id_offre)
    except ErreurAts as erreur:
        logger.warning("Identité SmartRecruiters de %s non vérifiée : %s", entreprise, erreur)
        return None
    if publiee is None or normaliser_entreprise(publiee.entreprise) != normaliser_entreprise(
        entreprise
    ):
        logger.info(
            "SmartRecruiters %s : le compte ne correspond pas à %s, pas d'ajout",
            reference.slug,
            entreprise,
        )
        return None
    return publiee.entreprise


def _premier_acces(urls: Sequence[str]) -> AccesAts | None:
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


def lignes_du_digest(session: Session, jour: date) -> Sequence[str]:
    """Une ligne par Entreprise cible ajoutée depuis le dernier Digest envoyé."""
    dernier = session.scalar(select(func.max(DigestEnvoye.envoye_le)))
    requete = select(EtatEntrepriseCible).where(EtatEntrepriseCible.ajoutee_le.is_not(None))
    if dernier is not None:
        requete = requete.where(EtatEntrepriseCible.ajoutee_le > dernier)
    return [
        f"Nouvelle Entreprise cible : {etat.nom} ({etat.ats})"
        for etat in session.scalars(requete.order_by(EtatEntrepriseCible.ajoutee_le))
    ]


SECTIONS_DIGEST.ajouter(lignes_du_digest)
