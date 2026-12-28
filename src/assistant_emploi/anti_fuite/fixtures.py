"""Test générique des fixtures et de `extension/` : email hors allowlist,
téléphone, paramètre d'URL de type jeton.

Les segments qui ressemblent à du base64 ou du base64url (remplissage facultatif) sont décodés et
passent la même vérification : un lien de suivi peut coder l'adresse de son destinataire (le
dernier segment des liens `emails.hellowork.com/clic/…`).

`tests/fixtures/allowlist.txt` (facultatif) ajoute des domaines d'email autorisés, un par ligne :
domaine du persona, expéditeurs des Sources.
"""

import base64
import binascii
import re
from dataclasses import dataclass
from pathlib import Path

NOM_ALLOWLIST = "allowlist.txt"
DOSSIERS_GENERES = frozenset({"node_modules", ".output", ".wxt", "web-ext-artifacts"})
"""Les dossiers non commités de `extension/`."""
DOMAINES_PAR_DEFAUT = frozenset({"example.com", "example.org", "example.net"})
MASQUES = frozenset({"redacted", "xxx", "xxxx", "masque"})

EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
TELEPHONE_FR = re.compile(r"(?<![\w.+])(?:\+33|0033|0)\s?[1-9](?:[\s.\-]?\d{2}){4}(?!\d)")
TELEPHONE_INTERNATIONAL = re.compile(
    r"(?<![\w.+])\+\d{1,3}[\s.\-]?\d(?:[\s.\-]?\d{2,3}){3,4}(?!\d)"
)
JETON = re.compile(
    r"[?&;](?:token|access_token|id_token|refresh_token|auth|authkey|key|api_key|apikey|sig"
    r"|signature|sid|session|sessionid|jwt|secret|password|pwd|code|otp)=([^&\s<>\"')]+)",
    re.IGNORECASE,
)


SEGMENT_BASE64 = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{16,}={0,2}")
"""Un segment candidat : 16 caractères au moins (12 octets décodés, assez pour une adresse)."""


@dataclass(frozen=True)
class Trouvaille:
    fichier: str
    numero_ligne: int
    type_fuite: str


def _domaines_autorises(dossier: Path) -> frozenset[str]:
    allowlist = dossier / NOM_ALLOWLIST
    if not allowlist.is_file():
        return DOMAINES_PAR_DEFAUT
    lignes = allowlist.read_text(encoding="utf-8").splitlines()
    return DOMAINES_PAR_DEFAUT | {ligne.strip().lower() for ligne in lignes if ligne.strip()}


def _autorise(domaine: str, autorises: frozenset[str]) -> bool:
    domaine = domaine.lower()
    return any(domaine == a or domaine.endswith("." + a) for a in autorises)


def _motifs(ligne: str, autorises: frozenset[str]) -> list[str]:
    motifs = []
    if any(not _autorise(d, autorises) for d in EMAIL.findall(ligne)):
        motifs.append("email")
    if TELEPHONE_FR.search(ligne) or TELEPHONE_INTERNATIONAL.search(ligne):
        motifs.append("téléphone")
    if any(v.lower() not in MASQUES for v in JETON.findall(ligne)):
        motifs.append("jeton")
    return motifs


def decoder_base64(segment: str) -> str | None:
    """Le texte codé en base64 ou base64url par `segment`, s'il en est un : du texte UTF-8
    imprimable ; `None` sinon (un identifiant, un mot, du binaire)."""
    corps = segment.rstrip("=").replace("+", "-").replace("/", "_")
    try:
        texte = base64.urlsafe_b64decode(corps + "=" * (-len(corps) % 4)).decode("utf-8")
    except (binascii.Error, ValueError):  # UnicodeDecodeError est une ValueError
        return None
    return texte if texte.isprintable() else None


def textes_decodes(ligne: str) -> list[str]:
    """Les textes que les segments base64 de `ligne` codent. `/` est un caractère du base64 mais
    aussi le séparateur d'un chemin d'URL : chaque morceau entre `/` est essayé lui aussi."""
    candidats: list[str] = []
    for segment in SEGMENT_BASE64.findall(ligne):
        candidats.append(segment)
        if "/" in segment:
            candidats += [m for m in segment.split("/") if len(m) >= 16]
    return [t for c in dict.fromkeys(candidats) if (t := decoder_base64(c)) is not None]


def scan_fixtures(dossier: Path, ignores: frozenset[str] = frozenset()) -> list[Trouvaille]:
    """Trouvailles dans les fichiers texte de `dossier` (récursif, sauf les sous-dossiers nommés
    dans `ignores`) ; liste vide si tout est sain."""
    if not dossier.is_dir():
        return []
    autorises = _domaines_autorises(dossier)
    trouvailles: list[Trouvaille] = []
    for chemin in sorted(dossier.rglob("*")):
        if not chemin.is_file() or (chemin.parent == dossier and chemin.name == NOM_ALLOWLIST):
            continue
        if ignores.intersection(chemin.relative_to(dossier).parts[:-1]):
            continue
        try:
            texte = chemin.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        relatif = chemin.relative_to(dossier).as_posix()
        for numero, ligne in enumerate(texte.splitlines(), start=1):
            motifs = _motifs(ligne, autorises)
            for decode in textes_decodes(ligne):
                motifs += [m for m in _motifs(decode, autorises) if m not in motifs]
            trouvailles += [Trouvaille(relatif, numero, m) for m in motifs]
    return trouvailles
