"""Adaptateur IMAP du port `Messagerie`, vers Proton Bridge.

Bridge écoute en IMAP clair avec STARTTLS et un certificat auto-signé : la connexion reste sur le
réseau du compose (ou le loopback), donc le certificat n'est pas vérifié. Les identifiants sont
ceux que `info` affiche dans Bridge, pas ceux du compte Proton. La boîte n'est jamais modifiée :
dossiers ouverts en lecture seule, corps lus avec `BODY.PEEK`.
"""

import contextlib
import imaplib
import ssl
from collections.abc import Callable
from typing import Any

from assistant_emploi.config import Settings
from assistant_emploi.messagerie.eml import analyser_eml
from assistant_emploi.messagerie.port import Lot, MessageBrut, MessagerieInjoignable

DELAI_CONNEXION = 30.0


def _connecter_a_bridge(hote: str, port: int) -> imaplib.IMAP4:
    return imaplib.IMAP4(hote, port, timeout=DELAI_CONNEXION)


def _contexte_bridge() -> ssl.SSLContext:
    contexte = ssl.create_default_context()
    contexte.check_hostname = False
    contexte.verify_mode = ssl.CERT_NONE
    return contexte


class MessagerieImap:
    def __init__(
        self,
        hote: str,
        port: int,
        utilisateur: str | None,
        mot_de_passe: str | None,
        taille_lot: int = 100,
        connecter: Callable[[str, int], Any] = _connecter_a_bridge,
    ) -> None:
        self._hote = hote
        self._port = port
        self._utilisateur = utilisateur
        self._mot_de_passe = mot_de_passe
        self._taille_lot = taille_lot
        self._connecter = connecter

    def lire(self, dossier: str, apres_uid: int) -> Lot:
        if not self._utilisateur or not self._mot_de_passe:
            raise MessagerieInjoignable(
                "identifiants Bridge absents (BRIDGE_UTILISATEUR, BRIDGE_MOT_DE_PASSE)"
            )
        try:
            connexion = self._connecter(self._hote, self._port)
            try:
                connexion.starttls(ssl_context=_contexte_bridge())
                connexion.login(self._utilisateur, self._mot_de_passe)
                return self._lire_dossier(connexion, dossier, apres_uid)
            finally:
                with contextlib.suppress(imaplib.IMAP4.error, OSError):
                    connexion.logout()
        except (imaplib.IMAP4.error, OSError, ssl.SSLError) as erreur:
            raise MessagerieInjoignable(f"Bridge : {erreur}") from erreur

    def _lire_dossier(self, connexion: Any, dossier: str, apres_uid: int) -> Lot:
        etat, _ = connexion.select(dossier, readonly=True)
        if etat != "OK":
            raise MessagerieInjoignable(f"dossier {dossier!r} introuvable sur Bridge")
        uidvalidity = int(connexion.response("UIDVALIDITY")[1][0])
        _, reponse = connexion.uid("SEARCH", None, f"UID {apres_uid + 1}:*")
        # `n:*` rend au moins le dernier message, même quand son UID est inférieur à `n`.
        uids = sorted(u for u in map(int, (reponse[0] or b"").split()) if u > apres_uid)
        return Lot(uidvalidity, tuple(self._lire_messages(connexion, uids[: self._taille_lot])))

    @staticmethod
    def _lire_messages(connexion: Any, uids: list[int]) -> list[MessageBrut]:
        messages = []
        for uid in uids:
            _, donnees = connexion.uid("FETCH", str(uid), "(BODY.PEEK[])")
            brut = next(d[1] for d in donnees if isinstance(d, tuple))
            messages.append(analyser_eml(uid, brut))
        return messages


def messagerie_depuis_reglages(reglages: Settings) -> MessagerieImap:
    mot_de_passe = reglages.bridge_mot_de_passe
    return MessagerieImap(
        hote=reglages.bridge_hote,
        port=reglages.bridge_port_imap,
        utilisateur=reglages.bridge_utilisateur,
        mot_de_passe=mot_de_passe.get_secret_value() if mot_de_passe else None,
    )
