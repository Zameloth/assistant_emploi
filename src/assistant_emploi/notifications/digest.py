"""Le Digest : la notification quotidienne des Offres à regarder.

Usage, depuis la tâche planifiée `digest` :

    envoyer_digest(session, push, horloge=horloge)

Titre « N Offres à regarder » ; corps : les trois meilleures Offres du Tri (score · intitulé ·
entreprise), puis les lignes complémentaires des autres modules. Un tap ouvre `/tri`.

Un module ajoute ses lignes (Candidatures en attente, Entreprises cibles ajoutées…) en
enregistrant un fournisseur, `(session, jour) -> lignes`, dans `SECTIONS_DIGEST` :

    SECTIONS_DIGEST.ajouter(mes_lignes)

Un fournisseur en panne est journalisé et ignoré : il n'empêche jamais le Digest. Un jour sans
Offre à regarder, aucune notification ne part, même s'il y a des lignes complémentaires.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.models import DigestEnvoye
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.service import ResultatEnvoi, envoyer_a_tous
from assistant_emploi.suivi.cache import historique_entreprise
from assistant_emploi.suivi.tri import OffreATrier, lire_tri

logger = logging.getLogger(__name__)

NB_OFFRES_CITEES = 3

_ETATS_EN_CLAIR = {
    "en_preparation": "en préparation",
    "envoyee": "sans réponse",
    "en_entretien": "en entretien",
    "offre_recue": "offre reçue",
    "sans_reponse": "sans réponse",
}
"""L'état de la dernière Candidature, tel qu'on le lit dans le Digest ; sinon, l'état brut."""

FournisseurDeLignes = Callable[[Session, date], Sequence[str]]


class SectionsDigest:
    """Les fournisseurs de lignes complémentaires, appelés dans l'ordre où ils s'enregistrent."""

    def __init__(self) -> None:
        self._fournisseurs: list[FournisseurDeLignes] = []

    def ajouter(self, fournisseur: FournisseurDeLignes) -> None:
        self._fournisseurs.append(fournisseur)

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
    pile = lire_tri(session).pile
    if not pile or session.get(DigestEnvoye, jour) is not None:
        return None
    meilleures = pile[:NB_OFFRES_CITEES]
    titre = f"{len(pile)} Offre à regarder" if len(pile) == 1 else f"{len(pile)} Offres à regarder"
    corps = [*(_ligne(session, o) for o in meilleures), *sections.lignes(session, jour)]
    resultat = envoyer_a_tous(
        session,
        push,
        Notification(titre=titre, corps="\n".join(corps), url="/tri"),
        maintenant=horloge.maintenant(),
    )
    if resultat.envoyees:
        session.add(
            DigestEnvoye(
                jour=jour,
                envoye_le=horloge.maintenant(),
                nb_offres=len(pile),
                nb_appareils=resultat.envoyees,
            )
        )
    return resultat


def compter_digests_envoyes(session: Session) -> int:
    """Le nombre de Digests envoyés depuis le début : le compteur du SLO « Digest à l'heure »."""
    return session.scalar(select(func.count()).select_from(DigestEnvoye)) or 0


def _ligne(session: Session, offre: OffreATrier) -> str:
    score = offre.adequation.score or 0.0
    ligne = f"{score:.0f} · {offre.offre.titre} · {offre.offre.entreprise}"
    historique = historique_entreprise(session, offre.offre.entreprise)
    if historique:
        derniere = historique[-1]
        jour = derniere.envoyee_le or derniere.creee_le
        quand = f" le {jour:%d/%m}" if jour else ""
        ligne += f" · déjà candidaté{quand}, {_ETATS_EN_CLAIR.get(derniere.etat, derniere.etat)}"
    return ligne
