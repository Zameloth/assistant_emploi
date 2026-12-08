"""Ajout automatique d'une Entreprise cible, et sa ligne dans le Digest.

Usage, depuis le travail d'Adéquation du worker, une fois l'Offre évaluée :

    ajouter_entreprise_de_l_offre(depot, engine, client, offre_id, horloge)

Quand une Offre passe le Pré-tri et que son lien révèle un ATS supporté, son entreprise est
ajoutée à `entreprises_cibles.yaml` par un commit du service Dépôt ; le Digest suivant l'annonce
en une ligne (`lignes_du_digest`, enregistrée dans `SECTIONS_DIGEST`). Ce module dépend de la
collecte, de l'Adéquation et des notifications : il vit donc dans le worker.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime

from sqlalchemy import Engine, exists, or_, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import derniere_adequation
from assistant_emploi.collecte.ats.adaptateurs import SmartRecruiters
from assistant_emploi.collecte.ats.client import Client
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.dedup import normaliser_entreprise
from assistant_emploi.collecte.entreprises_cibles import etat_de, premier_acces
from assistant_emploi.collecte.models import EtatEntrepriseCible, OffreCanonique
from assistant_emploi.collecte.polling import cle_entreprise
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.depot.fichiers import AccesAts, EntrepriseCible
from assistant_emploi.depot.port import Depot, EcritureRefusee, EcrituresBloquees
from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.digest import SECTIONS_DIGEST

logger = logging.getLogger(__name__)


def ajouter_entreprise_de_l_offre(
    depot: Depot, engine: Engine, client: Client, offre_id: int, horloge: Horloge
) -> EntrepriseCible | None:
    """Ajoute l'entreprise de l'Offre aux Entreprises cibles si son lien révèle un ATS supporté ;
    renvoie l'Entreprise cible ajoutée, ou `None` si rien n'a été ajouté."""
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        entreprise, urls = offre.entreprise, offre.urls
        adequation = derniere_adequation(session, offre_id)
        a_l_aveugle = est_a_l_aveugle(session, offre_id)
    if a_l_aveugle:
        # L'ajout (et la ligne du Digest) dirait si l'Offre a passé le Pré-tri : il attend son
        # Label ; le dévoilement remet l'Adéquation en file, qui le retente.
        return None
    if adequation is None or adequation.etape_elimination == "pre_tri":
        return None  # seule une Offre qui passe le Pré-tri fait une Entreprise cible
    acces = premier_acces(urls)
    if acces is None or _a_un_etat(engine, acces):
        # Un état existe : l'entreprise est suivie, déjà ajoutée, ou retirée par Théo.
        return None
    cle = cle_entreprise(acces.ats, acces.slug)
    if any(
        isinstance(e.acces, AccesAts) and cle_entreprise(e.acces.ats, e.acces.slug) == cle
        for e in depot.entreprises_cibles()
    ):
        return None  # déjà au fichier (ajoutée à la main) : le polling lui donnera son état
    if acces.ats == "smartrecruiters":
        verifiee = _identite_smartrecruiters(client, urls, entreprise)
        if verifiee is None:
            return None
        entreprise = verifiee
    nouvelle = EntrepriseCible(nom=entreprise, acces=acces, ajout="automatique")
    # L'ajout est noté avant le commit : un retrait concurrent le voit, et un commit fait mais
    # dont la réponse s'est perdue (délai) sera confirmé par le polling, qui le verra au fichier.
    with Session(engine) as session, session.begin():
        if session.get(EtatEntrepriseCible, cle) is not None:
            return None  # un retrait ou un autre ajout est passé entre-temps
        etat = etat_de(session, acces, entreprise, horloge)
        etat.ajoutee_le = horloge.maintenant().astimezone(UTC)
    try:
        ajoutee = depot.ajouter_entreprise_cible(nouvelle)
    except (EcritureRefusee, EcrituresBloquees):
        _oublier(engine, cle)  # rien n'a été commité
        raise
    with Session(engine) as session, session.begin():
        etat = etat_de(session, acces, entreprise, horloge)
        if ajoutee:
            etat.presente = True
        else:
            etat.ajoutee_le = None  # déjà au fichier : rien à annoncer
    return nouvelle if ajoutee else None


def _a_un_etat(engine: Engine, acces: AccesAts) -> bool:
    with Session(engine) as session:
        return session.get(EtatEntrepriseCible, cle_entreprise(acces.ats, acces.slug)) is not None


def _oublier(engine: Engine, cle: str) -> None:
    with Session(engine) as session, session.begin():
        etat = session.get(EtatEntrepriseCible, cle)
        if etat is not None and not etat.presente:
            session.delete(etat)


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


def offres_du_polling_sans_adequation(engine: Engine) -> list[int]:
    """Les Offres du board d'une Entreprise cible suivie qui n'ont encore aucune Adéquation et
    que le polling n'a pas écartées, hors golden set : un polling interrompu entre le commit et
    la mise en file les a laissées là."""
    with Session(engine) as session:
        cles = list(session.scalars(select(EtatEntrepriseCible.cle)))
        if not cles:
            return []
        return list(
            session.scalars(
                select(OffreCanonique.id)
                .where(
                    or_(
                        *(
                            OffreCanonique.cle_ats.startswith(f"{cle}:", autoescape=True)
                            for cle in cles
                        )
                    ),
                    ~exists().where(Adequation.offre_id == OffreCanonique.id),
                    # Le golden set des Candidatures passées les garde sans Adéquation exprès : à
                    # l'aveugle. Une Offre d'alerte, elle, a besoin de la sienne pour entrer au Tri.
                    ~exists().where(
                        OffreGolden.offre_id == OffreCanonique.id,
                        OffreGolden.origine == "candidature",
                    ),
                    OffreCanonique.ecartee_du_pre_tri.is_(None),
                )
                .order_by(OffreCanonique.id)
            )
        )


def _a_annoncer():
    return select(EtatEntrepriseCible).where(
        EtatEntrepriseCible.ajoutee_le.is_not(None),
        EtatEntrepriseCible.annoncee_le.is_(None),
        EtatEntrepriseCible.presente.is_(True),
    )


def lignes_du_digest(session: Session, jour: date) -> Sequence[str]:
    """Une ligne par Entreprise cible ajoutée automatiquement, présente au fichier et pas encore
    annoncée."""
    return [
        f"Nouvelle Entreprise cible : {etat.nom} ({etat.ats})"
        for etat in session.scalars(_a_annoncer().order_by(EtatEntrepriseCible.ajoutee_le))
    ]


def noter_annoncees(session: Session, maintenant: datetime) -> None:
    """Le Digest est parti : les ajouts qu'il a cités ne reviennent plus."""
    for etat in session.scalars(_a_annoncer()):
        etat.annoncee_le = maintenant.astimezone(UTC)


SECTIONS_DIGEST.ajouter(lignes_du_digest, une_fois_envoye=noter_annoncees)
