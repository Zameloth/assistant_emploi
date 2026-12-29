"""Les Offres d'alerte labellisées à l'aveugle dans le Tri (#87).

Une Offre d'alerte est une Offre qu'un email d'alerte d'une Source (LinkedIn, WTTJ…) a fait
entrer dans l'assistant, par opposition à une Entreprise cible que l'assistant poll lui-même ou
à une Offre collée à la main (à ne pas confondre avec l'Alerte immédiate, la notification). Le
Protocole d'évaluation (#9) veut environ 45 d'entre elles dans le golden set, y compris des
Offres que l'utilisateur ignorerait.

À son entrée, chaque Offre d'alerte est tirée ou non au sort, de façon déterministe (un hachage
de son identifiant), tant que la cible n'est pas atteinte et dans la limite de quelques Offres
par Source et par jour (pour que le golden set couvre plusieurs Sources et plusieurs jours). Une
Offre tirée devient une Offre du golden set d'origine `alerte` : elle entre au Tri comme les
autres, à la fin de son Adéquation, mais sans rien montrer de cette Adéquation jusqu'au premier
geste de l'utilisateur, qui est son Label du golden set (ou, si elle n'a aucun texte et qu'il
n'existe plus, sa sortie du golden set, #150). Aucune Offre n'est retardée.

Fuite de timing acceptée (décision de l'utilisateur) : l'Offre éliminée au Pré-tri a une Adéquation
plus courte, donc elle est notifiée et entre au Tri plus tôt que celle qui passe ; le mécanisme ne
change pas, seul un observateur qui chronomètre les notifications peut le déduire.

Les Offres de tirage à l'aveugle (#103, `evaluation.tirage`) sont à l'aveugle exactement de la
même façon, mais ne comptent ni dans la cible des 45 ni dans le plafond par Source et par jour, et
ne déclenchent aucune notification.

Contrat d'appel : `tirer_pour_l_aveugle` est appelé par la lecture des alertes
(`collecte.alertes.lecture`), seulement pour une Offre nouvellement créée
(`resultat.creee` de `enregistrer_offre`), dans la même transaction, avant la mise en file de son
Adéquation (sinon une notification pourrait partir avant le tirage).
"""

import hashlib
from datetime import date

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import dernieres_adequations_terminees
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.golden_set import (
    ajouter_a_labelliser,
    fichiers_existants,
    ordre_a_l_aveugle,
)
from assistant_emploi.evaluation.models import (
    ORIGINES_A_L_AVEUGLE,
    Label,
    OffreGolden,
    OrigineGolden,
)
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.models import PresentationOffre
from assistant_emploi.suivi.models import OffreTriee

CIBLE_OFFRES_ALERTE = 45
"""Les Offres d'alerte du golden set d'après le Protocole d'évaluation du matching (#9)."""

PART_TIREE = 15
"""Le pourcentage des Offres d'alerte que le tirage retient. Modeste : les 45 places se remplissent
sur plusieurs semaines, et non en quelques jours sur une seule Source."""

PLAFOND_PAR_SOURCE_ET_JOUR = 3
"""Au plus ce nombre d'Offres tirées par Source et par jour (celui de l'horloge)."""

_VERROU_DU_TIRAGE = 87


def empreinte_du_tirage(offre_id: int) -> int:
    """Un nombre de 0 à 99, stable, tiré du hachage de l'identifiant de l'Offre."""
    empreinte = hashlib.sha256(f"offre-d-alerte:{offre_id}".encode()).digest()
    return int.from_bytes(empreinte[:8], "big") % 100


def dans_le_tirage(offre_id: int, part: int = PART_TIREE) -> bool:
    return empreinte_du_tirage(offre_id) < part


def tirer_pour_l_aveugle(
    session: Session,
    offre_id: int,
    source: str,
    horloge: Horloge,
    *,
    cible: int = CIBLE_OFFRES_ALERTE,
    part: int = PART_TIREE,
    par_source_et_jour: int = PLAFOND_PAR_SOURCE_ET_JOUR,
) -> bool:
    """Tire au sort une Offre d'alerte nouvellement créée, de la Source `source` (celle de
    l'Apparition ; la casse est sans effet) : vrai si elle est tirée (elle est alors ajoutée au
    golden set), y compris si elle l'était déjà, même si l'utilisateur a depuis donné son Label.
    Une fois `cible` Offres d'alerte tirées (sans celles sorties du golden set faute de texte), ou
    `par_source_et_jour` pour cette Source aujourd'hui (elles comprises), plus aucune ne l'est.
    Une Offre déjà vue (Adéquation terminée, présentée, triée ou labellisée au Tri) n'est jamais
    tirée : son score n'est plus un secret. L'appelant valide la session ; deux tirages
    concurrents s'attendent (verrou PostgreSQL), donc la cible n'est jamais dépassée."""
    source = source.strip().casefold()  # « LinkedIn » et « linkedin » : un seul plafond
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:cle)"), {"cle": _VERROU_DU_TIRAGE})
    if (deja := session.get(OffreGolden, offre_id)) is not None:
        return deja.origine == "alerte"
    if _deja_vue(session, offre_id) or not dans_le_tirage(offre_id, part):
        return False
    tirees = select(func.count()).select_from(OffreGolden).where(OffreGolden.origine == "alerte")
    jour = horloge.aujourd_hui()
    if (session.scalar(tirees.where(OffreGolden.sortie_le.is_(None))) or 0) >= cible:
        return False
    aujourd_hui = session.scalar(tirees.where(OffreGolden.source == source, _jour(jour))) or 0
    if aujourd_hui >= par_source_et_jour:
        return False
    ajouter_a_labelliser(session, offre_id, f"alerte_{offre_id}", horloge, origine="alerte")
    golden = session.get_one(OffreGolden, offre_id)
    golden.source, golden.tiree_le_jour = source, jour
    session.flush()
    return True


def devoiler_les_labellisees(session: Session, depot: Depot, horloge: Horloge) -> list[int]:
    """Dévoile les Offres à l'aveugle (d'alerte ou de tirage) dont le fichier de Label existe dans
    le Dépôt emploi : le Dépôt l'emporte (ADR 0001), que la base ait manqué le dévoilement (commit
    perdu, base restaurée) ou que l'utilisateur ait écrit le fichier à la main. Renvoie les
    identifiants des Offres d'alerte, dont l'appelant remet l'Adéquation en file (l'Entreprise cible
    différée) ; il valide la session.
    Le Dépôt n'est lu que s'il reste des Offres à l'aveugle."""
    aveugles = list(
        session.scalars(
            select(OffreGolden).where(
                OffreGolden.origine.in_(ORIGINES_A_L_AVEUGLE), OffreGolden.devoilee_le.is_(None)
            )
        )
    )
    if not aveugles:
        return []
    existants = fichiers_existants(depot.golden_set())
    retrouvees = [o for o in aveugles if o.id_golden in existants]
    for offre in retrouvees:
        offre.devoilee_le = horloge.maintenant()
    return [o.offre_id for o in retrouvees if attend_son_entreprise_cible(o.origine)]


def _jour(jour: date):
    return OffreGolden.tiree_le_jour == jour


def _deja_vue(session: Session, offre_id: int) -> bool:
    return bool(
        dernieres_adequations_terminees(session, [offre_id])
        or session.get(OffreTriee, offre_id)
        or session.get(PresentationOffre, offre_id)
        or session.scalar(select(Label.id).where(Label.offre_id == offre_id))
    )


def est_d_origine(session: Session, offre_id: int, origine: OrigineGolden) -> bool:
    """L'Offre est entrée au golden set avec cette origine, qu'elle ait été dévoilée ou non, et même
    si elle en est sortie."""
    return (
        session.scalar(
            select(OffreGolden.offre_id).where(
                OffreGolden.offre_id == offre_id, OffreGolden.origine == origine
            )
        )
        is not None
    )


def est_une_offre_d_alerte(session: Session, offre_id: int) -> bool:
    """L'Offre a été tirée au sort comme Offre d'alerte, qu'elle ait été dévoilée ou non."""
    return est_d_origine(session, offre_id, "alerte")


def attend_son_entreprise_cible(origine: OrigineGolden) -> bool:
    """Seule une Offre d'alerte voit l'ajout de son Entreprise cible différé tant qu'elle est à
    l'aveugle (son dévoilement remet donc son Adéquation en file) : une Offre de tirage vient
    d'une Entreprise cible déjà suivie."""
    return origine == "alerte"


def est_a_l_aveugle(session: Session, offre_id: int) -> bool:
    """L'Offre est une Offre d'alerte tirée, ou de tirage, sans le Label de l'utilisateur, et
    toujours au golden set."""
    return offre_id in a_l_aveugle(session, [offre_id])


def a_l_aveugle(session: Session, offre_ids: list[int]) -> set[int]:
    """Parmi ces Offres, celles qu'il faut encore montrer sans Adéquation."""
    return set(rang_a_l_aveugle(session, offre_ids))


def rang_a_l_aveugle(session: Session, offre_ids: list[int]) -> dict[int, str]:
    """Parmi ces Offres, celles qu'il faut encore montrer sans Adéquation, avec leur clé de rang
    (`ordre_a_l_aveugle`) : rien qui dise leur score ni l'ordre de la collecte."""
    if not offre_ids:
        return {}
    lignes = session.execute(
        select(OffreGolden.offre_id, OffreGolden.id_golden).where(
            OffreGolden.offre_id.in_(offre_ids),
            OffreGolden.origine.in_(ORIGINES_A_L_AVEUGLE),
            OffreGolden.devoilee_le.is_(None),
        )
    )
    return {offre_id: ordre_a_l_aveugle(id_golden) for offre_id, id_golden in lignes}
