"""Adaptateur factice du port `Messagerie` : une boîte en mémoire alimentée par des `.eml`."""

from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from pathlib import Path

from assistant_emploi.messagerie.eml import analyser_eml
from assistant_emploi.messagerie.port import (
    ALERTES,
    BOITE_DE_RECEPTION,
    ENVOYES,
    Boite,
    Lot,
    MessagerieInjoignable,
)

SOUS_DOSSIERS = {"INBOX": BOITE_DE_RECEPTION, "Alertes": ALERTES, "Sent": ENVOYES}
"""Les sous-dossiers d'un répertoire de fixtures, et le dossier IMAP qu'ils représentent."""


class MessagerieFactice:
    def __init__(self) -> None:
        self._dossiers: dict[str, list[tuple[int, bytes, datetime | None]]] = {}
        self._uidvalidity: dict[str, int] = {}
        self._injoignable = False
        self._taille_lot: int | None = None

    @classmethod
    def depuis_fixtures(cls, racine: Path) -> "MessagerieFactice":
        boite = cls()
        for nom, dossier in SOUS_DOSSIERS.items():
            for chemin in sorted((racine / nom).glob("*.eml")):
                boite.deposer(dossier, chemin.read_bytes())
        return boite

    def deposer(self, dossier: str, eml: bytes, date_interne: datetime | None = None) -> int:
        """Ajoute un message au dossier et rend son UID. `date_interne` : la date de réception
        que noterait le serveur."""
        messages = self._dossiers.setdefault(dossier, [])
        uid = messages[-1][0] + 1 if messages else 1
        messages.append((uid, eml, date_interne))
        return uid

    def limiter_les_lots(self, taille: int) -> None:
        """Chaque `lire` ne rend que `taille` messages, comme l'adaptateur IMAP."""
        self._taille_lot = taille

    def couper(self) -> None:
        """Simule Bridge arrêté ou injoignable : `ouvrir` lève `MessagerieInjoignable`."""
        self._injoignable = True

    def rallumer(self) -> None:
        self._injoignable = False

    def renumeroter(self, dossier: str, supprimer: int = 0) -> None:
        """Simule un serveur qui change l'UIDVALIDITY : les UID repartent de 1, après la
        disparition des `supprimer` premiers messages."""
        self._uidvalidity[dossier] = self._uidvalidity.get(dossier, 1) + 1
        self._dossiers[dossier] = [
            (numero, eml, date)
            for numero, (_, eml, date) in enumerate(self._dossiers.get(dossier, [])[supprimer:], 1)
        ]

    def ouvrir(self) -> AbstractContextManager[Boite]:
        if self._injoignable:
            raise MessagerieInjoignable("Bridge ne répond pas")
        return nullcontext(self)

    def lire(self, dossier: str, apres_uid: int) -> Lot:
        messages = tuple(
            analyser_eml(uid, eml, date)
            for uid, eml, date in self._dossiers.get(dossier, [])
            if uid > apres_uid
        )[: self._taille_lot]
        return Lot(self._uidvalidity.get(dossier, 1), messages)
