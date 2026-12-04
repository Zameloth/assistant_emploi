"""Lecture d'un message RFC 822 (`.eml` ou réponse `FETCH`) en `MessageBrut`.

Un mail mal formé (date illisible, jeu de caractères inconnu, octets nuls…) ne doit jamais faire
échouer la Relève : il est lu au mieux, et ce qui n'a pas pu l'être est consigné dans `anomalie`.
"""

import codecs
import hashlib
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

from assistant_emploi.messagerie.port import MessageBrut

_BALISES_MUETTES = {"style", "script", "head", "title"}
_BALISES_DE_BLOC = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table"}


def _propre(texte: str) -> str:
    """Postgres refuse `\\x00` dans un texte."""
    return texte.replace("\x00", "")


def _entete(message: Message, nom: str) -> str:
    try:
        return _propre(str(message.get(nom, "") or "").strip())
    except Exception:  # un en-tête illisible vaut un en-tête absent
        return ""


def _adresses(message: Message, entete: str) -> tuple[str, ...]:
    try:
        valeurs = [str(v) for v in message.get_all(entete, [])]
        return tuple(_propre(a).lower() for _, a in getaddresses(valeurs) if a)
    except Exception:
        return ()


class _HtmlEnTexte(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._muet = 0
        self.morceaux: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _BALISES_MUETTES:
            self._muet += 1
        elif tag in _BALISES_DE_BLOC:
            self.morceaux.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BALISES_MUETTES:
            self._muet = max(0, self._muet - 1)
        elif tag in _BALISES_DE_BLOC:
            self.morceaux.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._muet:
            self.morceaux.append(data)


def _html_en_texte(html: str) -> str:
    analyseur = _HtmlEnTexte()
    analyseur.feed(html)
    lignes = (" ".join(ligne.split()) for ligne in "".join(analyseur.morceaux).splitlines())
    return "\n".join(ligne for ligne in lignes if ligne)


def _decoder(partie: Message, anomalies: list[str]) -> str:
    octets = partie.get_payload(decode=True)
    if not isinstance(octets, bytes):
        return _propre(str(partie.get_payload()))
    charset = partie.get_content_charset() or "utf-8"
    try:
        codecs.lookup(charset)
    except LookupError:
        anomalies.append("jeu de caractères inconnu")
        charset = "utf-8"
    return _propre(octets.decode(charset, errors="replace").replace("\r\n", "\n"))


def _corps(message: Message, anomalies: list[str]) -> tuple[str, str | None]:
    """Le texte et le HTML du message, sans ses pièces jointes ; à défaut de tout corps, la
    première pièce jointe textuelle en tient lieu."""
    texte = html = joint = None
    for partie in message.walk():
        if partie.is_multipart():
            continue
        type_ = partie.get_content_type()
        if partie.get_content_disposition() == "attachment":
            if type_.startswith("text/") and joint is None:
                joint = partie
        elif type_ == "text/plain" and texte is None:
            texte = partie
        elif type_ == "text/html" and html is None:
            html = partie
    if texte is None and html is None and joint is not None:
        texte = joint
    corps_html = _decoder(html, anomalies) if html is not None else None
    if texte is not None:
        corps = _decoder(texte, anomalies)
    else:
        corps = _html_en_texte(corps_html) if corps_html is not None else ""
    return corps, corps_html


def _date(message: Message, anomalies: list[str]) -> tuple[datetime | None, str]:
    brut = _entete(message, "Date")
    try:
        date = parsedate_to_datetime(brut)
        # Sans fuseau (ou `-0000`), l'heure est celle d'UTC, jamais celle du container.
        date = date.replace(tzinfo=UTC) if date.tzinfo is None else date.astimezone(UTC)
        return date, brut
    except (TypeError, ValueError, IndexError, OverflowError):
        anomalies.append("date illisible" if brut else "date absente")
        return None, brut


def analyser_eml(uid: int, brut: bytes, date_interne: datetime | None = None) -> MessageBrut:
    """`date_interne` : la date de réception notée par le serveur IMAP (INTERNALDATE), qui
    remplace une `Date` absente ou illisible."""
    anomalies: list[str] = []
    message = BytesParser(policy=policy.default).parsebytes(brut)
    assert isinstance(message, EmailMessage)
    expediteurs = _adresses(message, "From")
    destinataires = _adresses(message, "To") + _adresses(message, "Cc")
    objet = _entete(message, "Subject")
    message_id = _entete(message, "Message-ID") or None
    date, date_brute = _date(message, anomalies)
    if date is None and date_interne is not None:
        date = date_interne.astimezone(UTC)
    corps, corps_html = _corps(message, anomalies)
    expediteur = expediteurs[0] if expediteurs else ""
    identite = (
        f"id:{message_id}"
        if message_id
        else "|".join([date_brute, expediteur, objet, ",".join(destinataires)])
    )
    return MessageBrut(
        uid=uid,
        message_id=message_id,
        empreinte=hashlib.sha256(identite.encode()).hexdigest(),
        expediteur=expediteur,
        destinataires=destinataires,
        objet=objet,
        recu_le=date,
        corps=corps,
        corps_html=corps_html,
        anomalie="; ".join(dict.fromkeys(anomalies)) or None,
    )
