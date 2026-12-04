"""Le Dossier de candidature en base, lu et écrit typé : « Je postule », génération, modifications
de contenu proposées. Repris par les Tours de relecture, l'écran de Relecture et « prête »."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import en_utc
from assistant_emploi.redaction.modeles import Citation
from assistant_emploi.redaction.models import (
    DossierEnBase,
    ModificationDeContenu,
    StatutGeneration,
    StatutModification,
)
from assistant_emploi.redaction.rapport import RapportVerification


class ModificationLue(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    fichier: str
    avant: str
    apres: str
    diff: str | None
    """Vide si `avant` ne figure pas mot pour mot dans le fichier : rien à appliquer."""
    justification: str
    statut: StatutModification
    proposee_le: datetime


class DossierLu(BaseModel):
    model_config = ConfigDict(frozen=True)

    dossier: str
    offre_id: int | None
    statut: StatutGeneration
    je_postule_le: datetime
    pret_a_relire_le: datetime | None
    langue: str | None
    variante_cv: str | None
    lettre: str | None
    rapport: RapportVerification | None
    justifications: dict[str, str]
    citations: list[Citation]
    version_prompt: str | None
    modele: str | None
    modifications_de_contenu: list[ModificationLue]


def inscrire_je_postule(session: Session, dossier: str, *, offre_id: int, moment: datetime) -> None:
    """Enregistre « Je postule » : le Dossier est à générer. L'appelant commite."""
    session.add(
        DossierEnBase(
            dossier=dossier,
            offre_id=offre_id,
            statut="en_attente",
            je_postule_le=moment.astimezone(UTC),
        )
    )
    session.flush()


def lire_dossier(session: Session, dossier: str) -> DossierLu | None:
    ligne = session.get(DossierEnBase, dossier)
    if ligne is None:
        return None
    modifications = session.scalars(
        select(ModificationDeContenu)
        .where(ModificationDeContenu.dossier == dossier)
        .order_by(ModificationDeContenu.id)
    )
    return DossierLu(
        dossier=ligne.dossier,
        offre_id=ligne.offre_id,
        statut=ligne.statut,
        je_postule_le=en_utc(ligne.je_postule_le),
        pret_a_relire_le=en_utc(ligne.pret_a_relire_le) if ligne.pret_a_relire_le else None,
        langue=ligne.langue,
        variante_cv=ligne.variante_cv,
        lettre=ligne.lettre,
        rapport=RapportVerification.model_validate(ligne.rapport) if ligne.rapport else None,
        justifications=ligne.justifications or {},
        citations=[Citation.model_validate(c) for c in ligne.citations or []],
        version_prompt=ligne.version_prompt,
        modele=ligne.modele,
        modifications_de_contenu=[
            ModificationLue(
                id=m.id,
                fichier=m.fichier,
                avant=m.avant,
                apres=m.apres,
                diff=m.diff,
                justification=m.justification,
                statut=m.statut,
                proposee_le=en_utc(m.proposee_le),
            )
            for m in modifications
        ],
    )
