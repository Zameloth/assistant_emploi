"""Lecture d'un message RFC 822 (`.eml` ou réponse `FETCH`) en `MessageBrut`."""

from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime

from assistant_emploi.messagerie.port import MessageBrut


def _adresses(message: EmailMessage, entete: str) -> tuple[str, ...]:
    valeurs = [str(v) for v in message.get_all(entete, [])]
    return tuple(a.lower() for _, a in getaddresses(valeurs) if a)


def _corps(message: EmailMessage) -> str:
    partie = message.get_body(preferencelist=("plain", "html"))
    return partie.get_content() if partie is not None else ""


def analyser_eml(uid: int, brut: bytes) -> MessageBrut:
    message = BytesParser(policy=policy.default).parsebytes(brut)
    assert isinstance(message, EmailMessage)
    expediteurs = _adresses(message, "From")
    date = message.get("Date")
    recu_le = (
        parsedate_to_datetime(str(date)).astimezone(UTC) if date else datetime.fromtimestamp(0, UTC)
    )
    return MessageBrut(
        uid=uid,
        message_id=str(message["Message-ID"]).strip() if message["Message-ID"] else None,
        expediteur=expediteurs[0] if expediteurs else "",
        destinataires=_adresses(message, "To") + _adresses(message, "Cc"),
        objet=str(message.get("Subject", "")),
        recu_le=recu_le,
        corps=_corps(message),
    )
