"""La Relève : lire les nouveaux messages de chaque dossier et les stocker."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from croniter import croniter
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.horloge import PARIS, Horloge
from assistant_emploi.messagerie.filtre import Filtre
from assistant_emploi.messagerie.models import CurseurReleve, MessageReleve, StatutMessage
from assistant_emploi.messagerie.port import (
    ALERTES,
    BOITE_DE_RECEPTION,
    DOSSIERS_RELEVES,
    ENVOYES,
    Boite,
    Lot,
    Messagerie,
)

CRON_RELEVE: Final = "5-55/10 6-22 * * *"
"""Toutes les 10 minutes de 6 h à 22 h 55 (Paris) : le cron évite de lui-même la sauvegarde, et un
mail reçu la nuit est relevé à 6 h 05."""


def premiere_releve_apres(instant: datetime) -> datetime:
    """La première Relève prévue après `instant`, qu'elle ait réussi ou non."""
    return croniter(CRON_RELEVE, instant.astimezone(PARIS)).get_next(datetime)


@dataclass(frozen=True)
class RegleDossier:
    statut: StatutMessage
    """Le statut d'un message gardé."""
    filtrer: bool = False
    """Le filtre déterministe s'applique-t-il ?"""


REGLES: Final = {
    BOITE_DE_RECEPTION: RegleDossier("a_traiter", filtrer=True),
    ALERTES: RegleDossier("en_attente_de_lecture"),
    ENVOYES: RegleDossier("envoye"),
}


def relever(
    messagerie: Messagerie, engine: Engine, horloge: Horloge, filtre: Filtre | None = None
) -> None:
    """Relève chaque dossier au-delà de son dernier UID vu. Une seule connexion à la boîte ;
    le réseau n'est jamais lu dans une transaction de la base."""
    releveur = _Releveur(engine, horloge, filtre or Filtre())
    with messagerie.ouvrir() as boite:
        for dossier in DOSSIERS_RELEVES:
            # Un lot par transaction : un dossier long à relever garde sa progression si la
            # Relève est interrompue.
            while releveur.relever_un_lot(boite, dossier):
                pass


@dataclass(frozen=True)
class _Releveur:
    engine: Engine
    horloge: Horloge
    filtre: Filtre

    def relever_un_lot(self, boite: Boite, dossier: str) -> bool:
        """Relève un lot ; vrai si le dossier en avait encore à donner."""
        with Session(self.engine) as session:
            curseur = session.get(CurseurReleve, dossier)
            connu = (curseur.uidvalidity, curseur.dernier_uid) if curseur else None
        lot = boite.lire(dossier, connu[1] if connu else 0)
        reinitialise = connu is not None and lot.uidvalidity != connu[0]
        if reinitialise:
            # Le serveur a renuméroté le dossier : les UID connus ne valent plus. On relit tout ;
            # les messages déjà stockés sont reconnus à leur empreinte.
            lot = boite.lire(dossier, 0)
        self._enregistrer(dossier, lot, reinitialise)
        return bool(lot.messages)

    def _enregistrer(self, dossier: str, lot: Lot, reinitialise: bool) -> None:
        regle = REGLES[dossier]
        with Session(self.engine) as session, session.begin():
            curseur = session.get(CurseurReleve, dossier)
            if curseur is None:
                curseur = CurseurReleve(dossier=dossier, uidvalidity=lot.uidvalidity, dernier_uid=0)
                session.add(curseur)
            if reinitialise:
                curseur.uidvalidity, curseur.dernier_uid = lot.uidvalidity, 0
            deja_releves = set(
                session.scalars(
                    select(MessageReleve.empreinte).where(
                        MessageReleve.dossier == dossier,
                        MessageReleve.empreinte.in_([m.empreinte for m in lot.messages]),
                    )
                )
            )
            maintenant = self.horloge.maintenant().astimezone(UTC)
            for message in lot.messages:
                if message.empreinte in deja_releves:
                    continue
                motif = self.filtre.motif_d_ecart(message.expediteur) if regle.filtrer else None
                session.add(
                    MessageReleve(
                        dossier=dossier,
                        uidvalidity=lot.uidvalidity,
                        uid=message.uid,
                        message_id=message.message_id,
                        empreinte=message.empreinte,
                        expediteur=message.expediteur,
                        destinataires=list(message.destinataires),
                        objet=message.objet,
                        recu_le=message.recu_le or maintenant,
                        corps=None if motif else message.corps,
                        corps_html=None if motif else message.corps_html,
                        anomalie=message.anomalie,
                        statut="ecarte" if motif else regle.statut,
                        motif_ecart=motif,
                        releve_le=maintenant,
                    )
                )
            if lot.messages:
                curseur.dernier_uid = lot.messages[-1].uid
