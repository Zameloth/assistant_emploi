"""Les Offres d'alerte labellisées à l'aveugle dans le Tri (#87).

Une Offre d'alerte est une Offre qu'un email d'alerte d'une Source (LinkedIn, WTTJ…) a fait
entrer dans l'assistant, par opposition à une Entreprise cible que l'assistant poll lui-même ou
à une Offre collée à la main. Le Protocole d'évaluation (#9) veut environ 45 d'entre elles dans
le golden set, y compris des Offres que Théo ignorerait.

À son entrée, chaque Offre d'alerte est tirée ou non au sort, de façon déterministe (un hachage
de son identifiant) et tant que la cible n'est pas atteinte. Une Offre tirée devient une Offre
du golden set d'origine `alerte` : elle arrive dans le Tri tout de suite, comme les autres, mais
sans rien montrer de son Adéquation jusqu'au premier geste de Théo, qui est son Label du golden
set. Aucune Offre n'est retardée.
"""

import hashlib

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import Horloge

CIBLE_OFFRES_ALERTE = 45
"""Les Offres d'alerte du golden set d'après le Protocole d'évaluation du matching (#9)."""

PART_TIREE = 50
"""Le pourcentage des Offres d'alerte que le tirage retient, tant que la cible n'est pas
atteinte."""


def _dans_le_tirage(offre_id: int) -> bool:
    empreinte = hashlib.sha256(f"offre-d-alerte:{offre_id}".encode()).digest()
    return int.from_bytes(empreinte[:8], "big") % 100 < PART_TIREE


def tirer_pour_l_aveugle(
    session: Session, offre_id: int, horloge: Horloge, *, cible: int = CIBLE_OFFRES_ALERTE
) -> bool:
    """Tire au sort une Offre d'alerte qui vient d'entrer : vrai si elle sera labellisée à
    l'aveugle (elle est alors ajoutée au golden set). Une Offre déjà tirée l'est toujours ; une
    fois `cible` Offres d'alerte tirées, plus aucune ne l'est. L'appelant valide la session."""
    if session.get(OffreGolden, offre_id) is not None:
        return est_a_l_aveugle(session, offre_id)
    deja = session.scalar(
        select(func.count()).select_from(OffreGolden).where(OffreGolden.origine == "alerte")
    )
    if (deja or 0) >= cible or not _dans_le_tirage(offre_id):
        return False
    ajouter_a_labelliser(session, offre_id, f"alerte_{offre_id}", horloge, origine="alerte")
    session.flush()
    return True


def est_a_l_aveugle(session: Session, offre_id: int) -> bool:
    """L'Offre est une Offre d'alerte tirée dont Théo n'a pas encore donné le Label."""
    return offre_id in a_l_aveugle(session, [offre_id])


def a_l_aveugle(session: Session, offre_ids: list[int]) -> set[int]:
    """Parmi ces Offres, celles qu'il faut encore montrer sans Adéquation."""
    if not offre_ids:
        return set()
    return set(
        session.scalars(
            select(OffreGolden.offre_id).where(
                OffreGolden.offre_id.in_(offre_ids),
                OffreGolden.origine == "alerte",
                OffreGolden.devoilee_le.is_(None),
            )
        )
    )
