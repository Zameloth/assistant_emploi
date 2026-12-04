"""Adaptateur factice du port `Messagerie` : une boîte en mémoire alimentée par des `.eml`."""

from pathlib import Path

from assistant_emploi.messagerie.eml import analyser_eml
from assistant_emploi.messagerie.port import (
    ALERTES,
    BOITE_DE_RECEPTION,
    ENVOYES,
    Lot,
    MessagerieInjoignable,
)

SOUS_DOSSIERS = {"INBOX": BOITE_DE_RECEPTION, "Alertes": ALERTES, "Sent": ENVOYES}
"""Les sous-dossiers d'un répertoire de fixtures, et le dossier IMAP qu'ils représentent."""


class MessagerieFactice:
    def __init__(self) -> None:
        self._dossiers: dict[str, list[tuple[int, bytes]]] = {}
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

    def deposer(self, dossier: str, eml: bytes) -> int:
        """Ajoute un message au dossier et rend son UID."""
        messages = self._dossiers.setdefault(dossier, [])
        uid = messages[-1][0] + 1 if messages else 1
        messages.append((uid, eml))
        return uid

    def limiter_les_lots(self, taille: int) -> None:
        """Chaque `lire` ne rend que `taille` messages, comme l'adaptateur IMAP."""
        self._taille_lot = taille

    def couper(self) -> None:
        """Simule Bridge arrêté ou injoignable : `lire` lève `MessagerieInjoignable`."""
        self._injoignable = True

    def rallumer(self) -> None:
        self._injoignable = False

    def renumeroter(self, dossier: str, supprimer: int = 0) -> None:
        """Simule un serveur qui change l'UIDVALIDITY : les UID repartent de 1, après la
        disparition des `supprimer` premiers messages."""
        self._uidvalidity[dossier] = self._uidvalidity.get(dossier, 1) + 1
        self._dossiers[dossier] = [
            (numero, eml)
            for numero, (_, eml) in enumerate(self._dossiers.get(dossier, [])[supprimer:], 1)
        ]

    def lire(self, dossier: str, apres_uid: int) -> Lot:
        if self._injoignable:
            raise MessagerieInjoignable("Bridge ne répond pas")
        messages = tuple(
            analyser_eml(uid, eml)
            for uid, eml in self._dossiers.get(dossier, [])
            if uid > apres_uid
        )[: self._taille_lot]
        return Lot(self._uidvalidity.get(dossier, 1), messages)
