"""Le live set : les Labels que l'utilisateur donne en triant les Offres (GLOSSARY.md)."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.evaluation.models import Label, MotifNoGo, ValeurLabel


@dataclass(frozen=True)
class LabelLu:
    valeur: ValeurLabel
    motif: MotifNoGo | None
    note: str | None


def noter_label(
    session: Session,
    offre_id: int,
    valeur: ValeurLabel,
    *,
    adequation_id: int | None,
    donne_le: datetime,
    motif: MotifNoGo | None = None,
    note: str | None = None,
) -> None:
    """Note le Label de l'Offre ; le dernier geste l'emporte (un Label par Offre). Une note sans
    motif vaut motif « autre ». `adequation_id` : l'Adéquation que l'utilisateur avait sous les
    yeux. L'appelant valide la session."""
    if valeur == "go" and (motif or note):
        raise ValueError("seul un no-go porte un motif")
    note = (note or "").strip() or None
    label = session.scalar(select(Label).where(Label.offre_id == offre_id)) or Label(
        offre_id=offre_id
    )
    label.valeur = valeur
    label.motif = motif or ("autre" if note else None)
    label.note = note
    label.adequation_id = adequation_id
    label.donne_le = donne_le.astimezone(UTC)
    session.add(label)


def lire_label(session: Session, offre_id: int) -> LabelLu | None:
    label = session.scalar(select(Label).where(Label.offre_id == offre_id))
    return LabelLu(label.valeur, label.motif, label.note) if label else None
