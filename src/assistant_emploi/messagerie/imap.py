"""Adaptateur IMAP du port `Messagerie`, vers Proton Bridge.

Bridge écoute en IMAP clair avec STARTTLS et un certificat auto-signé : la connexion reste sur le
réseau du compose (ou le loopback), donc le certificat n'est pas vérifié. Les identifiants sont
ceux que `info` affiche dans Bridge, pas ceux du compte Proton. La boîte n'est jamais modifiée :
dossiers ouverts en lecture seule, corps lus avec `BODY.PEEK`.
"""

import contextlib
import imaplib
import re
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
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

    @contextmanager
    def ouvrir(self) -> Iterator["_BoiteImap"]:
        if not self._utilisateur or not self._mot_de_passe:
            raise MessagerieInjoignable(
                "identifiants Bridge absents (BRIDGE_UTILISATEUR, BRIDGE_MOT_DE_PASSE)"
            )
        try:
            connexion = self._connecter(self._hote, self._port)
            connexion.starttls(ssl_context=_contexte_bridge())
            connexion.login(self._utilisateur, self._mot_de_passe)
        except (imaplib.IMAP4.error, OSError, ssl.SSLError) as erreur:
            raise MessagerieInjoignable(f"Bridge : {erreur}") from erreur
        try:
            yield _BoiteImap(connexion, self._taille_lot)
        finally:
            with contextlib.suppress(imaplib.IMAP4.error, OSError):
                connexion.logout()


_UID = re.compile(rb"UID (\d+)")
_DATE_INTERNE = re.compile(rb'INTERNALDATE "([^"]+)"')


def _date_interne(entete: bytes) -> datetime | None:
    trouve = _DATE_INTERNE.search(entete)
    if trouve is None:
        return None
    try:
        return datetime.strptime(trouve[1].decode(), "%d-%b-%Y %H:%M:%S %z").astimezone(UTC)
    except ValueError:
        return None


class _BoiteImap:
    """Une connexion ouverte : un dossier à la fois, en lecture seule."""

    def __init__(self, connexion: Any, taille_lot: int) -> None:
        self._connexion = connexion
        self._taille_lot = taille_lot

    def lire(self, dossier: str, apres_uid: int) -> Lot:
        connexion = self._connexion
        try:
            etat, _ = connexion.select(dossier, readonly=True)
            if etat != "OK":
                raise MessagerieInjoignable(f"dossier {dossier!r} introuvable sur Bridge")
            uidvalidity = int(connexion.response("UIDVALIDITY")[1][0])
            _, reponse = connexion.uid("SEARCH", None, f"UID {apres_uid + 1}:*")
            # `n:*` rend au moins le dernier message, même quand son UID est inférieur à `n`.
            uids = sorted(u for u in map(int, (reponse[0] or b"").split()) if u > apres_uid)
            return Lot(uidvalidity, self._lire_messages(uids[: self._taille_lot]))
        except (imaplib.IMAP4.error, OSError, ssl.SSLError) as erreur:
            raise MessagerieInjoignable(f"Bridge : {erreur}") from erreur

    def _lire_messages(self, uids: list[int]) -> tuple[MessageBrut, ...]:
        if not uids:
            return ()
        _, donnees = self._connexion.uid(
            "FETCH", ",".join(map(str, uids)), "(UID INTERNALDATE BODY.PEEK[])"
        )
        messages = []
        for element in donnees:
            if not isinstance(element, tuple):
                continue  # la parenthèse fermante de la réponse
            entete, brut = element
            uid = _UID.search(entete)
            if uid:  # un message disparu entre SEARCH et FETCH n'a pas de réponse : ignoré
                messages.append(analyser_eml(int(uid[1]), brut, _date_interne(entete)))
        return tuple(sorted(messages, key=lambda m: m.uid))


def messagerie_depuis_reglages(reglages: Settings) -> MessagerieImap:
    mot_de_passe = reglages.bridge_mot_de_passe
    return MessagerieImap(
        hote=reglages.bridge_hote,
        port=reglages.bridge_port_imap,
        utilisateur=reglages.bridge_utilisateur,
        mot_de_passe=mot_de_passe.get_secret_value() if mot_de_passe else None,
    )
