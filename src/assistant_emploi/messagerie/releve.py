"""La relève : lire les nouveaux messages de chaque dossier et les stocker."""

from datetime import UTC

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.horloge import Horloge
from assistant_emploi.messagerie.filtre import Filtre
from assistant_emploi.messagerie.models import CurseurReleve, MessageReleve, StatutMessage
from assistant_emploi.messagerie.port import (
    ALERTES,
    BOITE_DE_RECEPTION,
    DOSSIERS_RELEVES,
    ENVOYES,
    Messagerie,
)

STATUT_PAR_DOSSIER: dict[str, StatutMessage] = {
    ALERTES: "en_attente_de_lecture",
    ENVOYES: "envoye",
}


def relever(
    messagerie: Messagerie, engine: Engine, horloge: Horloge, filtre: Filtre | None = None
) -> None:
    filtre = filtre or Filtre()
    for dossier in DOSSIERS_RELEVES:
        # Un lot par transaction : un dossier long à relever garde sa progression si la relève
        # est interrompue.
        while _relever_dossier(messagerie, engine, horloge, filtre, dossier):
            pass


def _relever_dossier(
    messagerie: Messagerie, engine: Engine, horloge: Horloge, filtre: Filtre, dossier: str
) -> bool:
    """Relève un lot ; vrai si le dossier en avait encore à donner."""
    with Session(engine) as session, session.begin():
        curseur = session.get(CurseurReleve, dossier)
        lot = messagerie.lire(dossier, curseur.dernier_uid if curseur else 0)
        if curseur and lot.uidvalidity != curseur.uidvalidity:
            # Le serveur a renuméroté le dossier : les UID connus ne valent plus. On relit tout ;
            # les messages déjà stockés sont reconnus plus bas à leur Message-ID.
            lot = messagerie.lire(dossier, 0)
            curseur.uidvalidity, curseur.dernier_uid = lot.uidvalidity, 0
        deja_releves = set(
            session.scalars(
                select(MessageReleve.message_id).where(
                    MessageReleve.dossier == dossier,
                    MessageReleve.message_id.in_([m.message_id for m in lot.messages]),
                )
            )
        )
        for message in lot.messages:
            if message.message_id in deja_releves:
                continue
            motif = (
                filtre.motif_d_ecart(message.expediteur) if dossier == BOITE_DE_RECEPTION else None
            )
            session.add(
                MessageReleve(
                    dossier=dossier,
                    uidvalidity=lot.uidvalidity,
                    uid=message.uid,
                    message_id=message.message_id,
                    expediteur=message.expediteur,
                    destinataires=list(message.destinataires),
                    objet=message.objet,
                    recu_le=message.recu_le,
                    corps=None if motif else message.corps,
                    statut="ecarte" if motif else STATUT_PAR_DOSSIER.get(dossier, "a_traiter"),
                    motif_ecart=motif,
                    releve_le=horloge.maintenant().astimezone(UTC),
                )
            )
        if curseur is None:
            curseur = CurseurReleve(dossier=dossier, uidvalidity=lot.uidvalidity, dernier_uid=0)
            session.add(curseur)
        if lot.messages:
            curseur.dernier_uid = lot.messages[-1].uid
        return bool(lot.messages)
