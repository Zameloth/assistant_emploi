"""Le Digest : la notification quotidienne des Offres à regarder.

Usage, depuis la tâche planifiée `digest` :

    envoyer_digest(session, push, horloge=horloge)

Titre « N Offres à regarder » ; corps : les trois meilleures Offres du Tri (score · intitulé ·
entreprise), une ligne « + N Offres à labelliser » pour les Offres d'alerte tirées pour l'aveugle
(#87 : ni citées, ni classées, leur score est secret), puis les lignes complémentaires des autres
modules. Un tap ouvre `/tri`.

Un module ajoute ses lignes (Candidatures en attente, Entreprises cibles ajoutées…) en
enregistrant un fournisseur, `(session, jour) -> lignes`, dans `SECTIONS_DIGEST` ; s'il doit
savoir quelles lignes sont parties, il donne aussi `une_fois_envoye(session, maintenant)`,
appelé dans la même transaction quand au moins un appareil a reçu le Digest :

    SECTIONS_DIGEST.ajouter(mes_lignes, une_fois_envoye=noter_annoncees)

Un fournisseur en panne est journalisé et ignoré : il n'empêche jamais le Digest. Un jour sans
Offre à regarder, aucune notification ne part, même s'il y a des lignes complémentaires.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.evaluation.tirage import offres_tirage
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.libelles import intitule_offre
from assistant_emploi.notifications.models import DigestEnvoye
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.presentation import offres_presentees, presenter
from assistant_emploi.notifications.service import ResultatEnvoi, envoyer_a_tous
from assistant_emploi.suivi.cache import historique_entreprise
from assistant_emploi.suivi.etats import LIBELLES_ETAT
from assistant_emploi.suivi.tri import OffreATrier, lire_tri

logger = logging.getLogger(__name__)

NB_OFFRES_CITEES = 3

FournisseurDeLignes = Callable[[Session, date], Sequence[str]]
QuandEnvoye = Callable[[Session, datetime], None]


class SectionsDigest:
    """Les fournisseurs de lignes complémentaires, appelés dans l'ordre où ils s'enregistrent."""

    def __init__(self) -> None:
        self._fournisseurs: list[FournisseurDeLignes] = []
        self._quand_envoye: list[QuandEnvoye] = []

    def ajouter(
        self, fournisseur: FournisseurDeLignes, *, une_fois_envoye: QuandEnvoye | None = None
    ) -> None:
        self._fournisseurs.append(fournisseur)
        if une_fois_envoye is not None:
            self._quand_envoye.append(une_fois_envoye)

    def envoyees(self, session: Session, maintenant: datetime) -> None:
        """Le Digest est parti : chaque section note ce qu'elle a annoncé."""
        for quand_envoye in self._quand_envoye:
            quand_envoye(session, maintenant)

    def lignes(self, session: Session, jour: date) -> list[str]:
        lignes: list[str] = []
        for fournisseur in self._fournisseurs:
            try:
                lignes.extend(fournisseur(session, jour))
            except Exception:
                logger.exception("Digest : une section complémentaire est en panne, ignorée")
        return lignes


SECTIONS_DIGEST = SectionsDigest()
"""Les sections du Digest de production."""


def envoyer_digest(
    session: Session,
    push: Push,
    *,
    horloge: Horloge,
    sections: SectionsDigest = SECTIONS_DIGEST,
) -> ResultatEnvoi | None:
    """Envoie le Digest du jour ; `None` (rien n'est envoyé) un jour sans Offre à regarder, ou
    si le Digest du jour est déjà parti. L'appelant commite."""
    jour = horloge.aujourd_hui()
    # Les Offres de tirage à l'aveugle (#103) n'ont pas de Digest : à l'aveugle, ou dévoilées,
    # l'utilisateur les a vues au Tri.
    ecartees = offres_presentees(session) | offres_tirage(session)
    nouvelles = [o for o in lire_tri(session).pile if o.offre.id not in ecartees]
    if not nouvelles or session.get(DigestEnvoye, jour) is not None:
        return None
    # Les Offres à l'aveugle ne sont ni citées ni classées : leur score est un secret jusqu'au
    # geste de l'utilisateur ; une seule ligne les compte, quel que soit leur Verdict.
    meilleures = [o for o in nouvelles if not o.a_l_aveugle][:NB_OFFRES_CITEES]
    nb_a_labelliser = sum(o.a_l_aveugle for o in nouvelles)
    nb = len(nouvelles)
    titre = f"{nb} Offre à regarder" if nb == 1 else f"{nb} Offres à regarder"
    corps = [
        *(_ligne(session, o) for o in meilleures),
        *([_ligne_a_labelliser(nb_a_labelliser)] if nb_a_labelliser else []),
        *sections.lignes(session, jour),
    ]
    resultat = envoyer_a_tous(
        session,
        push,
        Notification(titre=titre, corps="\n".join(corps), url="/tri"),
        maintenant=horloge.maintenant(),
    )
    if resultat.envoyees:
        sections.envoyees(session, horloge.maintenant())
        presenter(
            session,
            (o.offre.id for o in nouvelles),
            par="digest",
            maintenant=horloge.maintenant(),
        )
        session.add(
            DigestEnvoye(
                jour=jour,
                envoye_le=horloge.maintenant(),
                nb_offres=nb,
                nb_appareils=resultat.envoyees,
            )
        )
    return resultat


def compter_digests_envoyes(session: Session) -> int:
    """Le nombre de Digests envoyés depuis le début, pour `/metrics` : le SLO « Digest à
    l'heure », lui, se mesure au heartbeat de la tâche."""
    return session.scalar(select(func.count()).select_from(DigestEnvoye)) or 0


def _ligne_a_labelliser(nb: int) -> str:
    return f"+ {nb} Offre à labelliser" if nb == 1 else f"+ {nb} Offres à labelliser"


def _ligne(session: Session, a_trier: OffreATrier) -> str:
    ligne = intitule_offre(a_trier.adequation.score, a_trier.offre.titre, a_trier.offre.entreprise)
    historique = historique_entreprise(session, a_trier.offre.entreprise)
    if historique:
        derniere = historique[-1]
        jour = derniere.envoyee_le or derniere.creee_le
        quand = f" le {jour:%d/%m}" if jour else ""
        ligne += f" · déjà candidaté{quand} ({LIBELLES_ETAT[derniere.etat].lower()})"
    return ligne
