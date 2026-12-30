"""« Fusionner » (#153) : le même poste sous deux Offres canoniques, l'une venue d'une Source
généraliste, l'autre du site ou de l'ATS de l'entreprise. La seconde est gardée, la
première est absorbée : ses Apparitions, et ce que l'utilisateur en a fait, passent sur l'Offre
gardée ; ses Adéquations sont supprimées. Sur confirmation de l'utilisateur seulement :
une fusion ne s'annule pas."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.evaluation.models import Label, OffreGolden
from assistant_emploi.notifications.models import PresentationOffre
from assistant_emploi.redaction.models import DossierEnBase
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.suivi.models import CandidatureEnCache, DecisionTri, OffreTriee


class FusionRefusee(ValueError):
    """Ces deux Offres ne fusionnent pas ; le message dit pourquoi, sans rien d'une Adéquation."""


@dataclass(frozen=True)
class ApercuFusion:
    """Ce que l'utilisateur voit avant de confirmer."""

    gardee: OffreCanonique
    absorbee: OffreCanonique
    decision: DecisionTri | None
    """La décision au Tri que l'Offre gardée aura ; vide sans décision, ou si la fusion est
    refusée."""
    refus: str | None


def apercevoir_la_fusion(session: Session, gardee_id: int, absorbee_id: int) -> ApercuFusion:
    """Ce que donnerait la fusion, sans rien changer. Lève `OffreInconnue`, ou `ValueError` pour une
    seule et même Offre."""
    gardee, absorbee = _les_deux(session, gardee_id, absorbee_id)
    refus = _refus(session, gardee, absorbee)
    decision = None if refus else _decision_a_garder(session, gardee_id, absorbee_id)
    return ApercuFusion(gardee, absorbee, decision.decision if decision else None, refus)


def fusionner(session: Session, gardee_id: int, absorbee_id: int) -> bool:
    """Fusionne l'Offre absorbée dans l'Offre gardée ; vrai si celle-ci n'a aucune Adéquation
    terminée, à mettre en file une fois la session validée. Lève `FusionRefusee`, `OffreInconnue`,
    ou `ValueError` pour une seule et même Offre. L'appelant valide la session, ou l'annule en
    entier.

    Les deux Offres sont verrouillées jusque-là : une écriture en cours pour l'une d'elles (« Je
    postule », tirage au golden set, Adéquation) passe avant, ou trouve l'Offre absorbée
    disparue."""
    gardee, absorbee = _les_deux(session, gardee_id, absorbee_id, verrouiller=True)
    if (refus := _refus(session, gardee, absorbee)) is not None:
        raise FusionRefusee(refus)

    for modele in (Apparition, CandidatureEnCache, DossierEnBase):
        session.execute(
            update(modele).where(modele.offre_id == absorbee_id).values(offre_id=gardee_id)
        )
    _garder(session, _decisions(session, gardee_id, absorbee_id), gardee_id)
    _garder(session, _labels(session, gardee_id, absorbee_id), gardee_id)
    _garder(session, _presentations(session, gardee_id, absorbee_id), gardee_id)
    _garder(session, _sorties_du_golden_set(session, gardee_id, absorbee_id), gardee_id)

    de_l_absorbee = select(Adequation.id).where(Adequation.offre_id == absorbee_id)
    session.execute(
        update(Label).where(Label.adequation_id.in_(de_l_absorbee)).values(adequation_id=None),
        execution_options={"synchronize_session": False},
    )
    session.execute(delete(Adequation).where(Adequation.offre_id == absorbee_id))

    _completer(session, gardee, absorbee)
    a_evaluer = not session.scalar(
        select(exists().where(Adequation.offre_id == gardee_id, Adequation.etape == "terminee"))
    )
    if a_evaluer:
        # Écartée, elle échapperait au rattrapage si la mise en file se perdait.
        gardee.ecartee_du_pre_tri = None
    session.flush()
    session.expire_all()
    return a_evaluer


def _les_deux(
    session: Session, gardee_id: int, absorbee_id: int, *, verrouiller: bool = False
) -> tuple[OffreCanonique, OffreCanonique]:
    if gardee_id == absorbee_id:
        raise ValueError("Une Offre ne fusionne pas avec elle-même.")
    # Dans l'ordre des identifiants : deux fusions croisées ne se bloquent pas l'une l'autre.
    requete = (
        select(OffreCanonique)
        .where(OffreCanonique.id.in_((gardee_id, absorbee_id)))
        .order_by(OffreCanonique.id)
    )
    if verrouiller:
        requete = requete.with_for_update().execution_options(populate_existing=True)
    offres = {offre.id: offre for offre in session.scalars(requete)}
    for offre_id in (gardee_id, absorbee_id):
        if offre_id not in offres:
            raise OffreInconnue(offre_id)
    return offres[gardee_id], offres[absorbee_id]


def _refus(session: Session, gardee: OffreCanonique, absorbee: OffreCanonique) -> str | None:
    ids = (gardee.id, absorbee.id)
    if session.scalar(
        select(exists().where(OffreGolden.offre_id.in_(ids), OffreGolden.sortie_le.is_(None)))
    ):
        return "L'une des deux Offres est au golden set : elle ne fusionne pas."
    candidatures = session.scalar(
        select(func.count())
        .select_from(CandidatureEnCache)
        .where(CandidatureEnCache.offre_id.in_(ids))
    )
    if candidatures == 2:
        return "Les deux Offres ont chacune leur Candidature : elles ne fusionnent pas."
    if gardee.cle_ats is not None and absorbee.cle_ats is not None:
        # Une Offre n'a qu'une clé d'ATS : le polling recréerait celle dont la clé se perdrait.
        return "Les deux Offres ont chacune leur page sur un ATS : elles ne fusionnent pas."
    return None


def _decisions(session: Session, gardee_id: int, absorbee_id: int) -> list[OffreTriee]:
    """Les décisions au Tri des deux Offres, celle à garder d'abord : la plus récente, mais
    « ignorée » ne l'emporte jamais sur un choix de l'utilisateur. À égalité, celle de l'Offre
    gardée (le tri est stable), comme pour les suivants."""
    decisions = _de_chacune(session, OffreTriee, gardee_id, absorbee_id)
    return sorted(
        decisions, key=lambda d: (d.decision != "ignoree", en_utc(d.decidee_le)), reverse=True
    )


def _decision_a_garder(session: Session, gardee_id: int, absorbee_id: int) -> OffreTriee | None:
    return next(iter(_decisions(session, gardee_id, absorbee_id)), None)


def _labels(session: Session, gardee_id: int, absorbee_id: int) -> list[Label]:
    labels = _de_chacune(session, Label, gardee_id, absorbee_id)
    return sorted(labels, key=lambda label: en_utc(label.donne_le), reverse=True)


def _presentations(session: Session, gardee_id: int, absorbee_id: int) -> list[PresentationOffre]:
    presentations = _de_chacune(session, PresentationOffre, gardee_id, absorbee_id)
    return sorted(presentations, key=lambda p: en_utc(p.presentee_le), reverse=True)


def _sorties_du_golden_set(session: Session, gardee_id: int, absorbee_id: int) -> list[OffreGolden]:
    """Une Offre sortie du golden set garde sa ligne (#150) : l'Offre gardée la prend, pour n'être
    jamais tirée à l'aveugle, elle que l'utilisateur a déjà vue."""
    return _de_chacune(session, OffreGolden, gardee_id, absorbee_id)


def _de_chacune[T: (OffreTriee, Label, PresentationOffre, OffreGolden)](
    session: Session, modele: type[T], gardee_id: int, absorbee_id: int
) -> list[T]:
    """La ligne de chacune des deux Offres, quand elle existe, celle de l'Offre gardée d'abord."""
    lignes = session.scalars(select(modele).where(modele.offre_id.in_((gardee_id, absorbee_id))))
    return sorted(lignes, key=lambda ligne: ligne.offre_id != gardee_id)


def _garder(
    session: Session,
    lignes: Sequence[OffreTriee | Label | PresentationOffre | OffreGolden],
    gardee_id: int,
) -> None:
    """Rattache la première ligne à l'Offre gardée et supprime les autres : une seule par Offre."""
    for ligne in lignes[1:]:
        session.delete(ligne)
    session.flush()  # libère la place avant de la prendre
    if lignes:
        lignes[0].offre_id = gardee_id
        session.flush()


def _completer(session: Session, gardee: OffreCanonique, absorbee: OffreCanonique) -> None:
    """Supprime l'Offre absorbée, et donne à l'Offre gardée ce qui lui manque : ville, contrat,
    télétravail, et la clé d'ATS avec le suivi de sa présence sur le board."""
    if not gardee.ville.strip():
        gardee.ville = absorbee.ville
    gardee.completer_champs(absorbee.champs)
    gardee.derniere_vue_le = max(en_utc(gardee.derniere_vue_le), en_utc(absorbee.derniere_vue_le))
    ouvertures = [en_utc(o.ouverte_le) for o in (gardee, absorbee) if o.ouverte_le]
    gardee.ouverte_le = max(ouvertures, default=None)
    presence = {
        champ: getattr(absorbee, champ)
        for champ in ("cle_ats", "lectures_sans_offre", "disparue_le", "disparue_de")
    }
    session.execute(delete(OffreCanonique).where(OffreCanonique.id == absorbee.id))
    if gardee.cle_ats is None:
        for champ, valeur in presence.items():
            setattr(gardee, champ, valeur)
