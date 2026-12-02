"""Test générique des fixtures : email hors allowlist, téléphone, paramètre d'URL de type jeton.

`tests/fixtures/allowlist.txt` (facultatif) ajoute des domaines d'email autorisés, un par ligne :
domaine du persona, expéditeurs des Sources.
"""

import re
from dataclasses import dataclass
from pathlib import Path

NOM_ALLOWLIST = "allowlist.txt"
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


def scan_fixtures(dossier: Path) -> list[Trouvaille]:
    """Trouvailles dans les fichiers texte de `dossier` (récursif) ; liste vide si tout est sain."""
    if not dossier.is_dir():
        return []
    autorises = _domaines_autorises(dossier)
    trouvailles: list[Trouvaille] = []
    for chemin in sorted(dossier.rglob("*")):
        if not chemin.is_file() or (chemin.parent == dossier and chemin.name == NOM_ALLOWLIST):
            continue
        try:
            texte = chemin.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        relatif = chemin.relative_to(dossier).as_posix()
        for numero, ligne in enumerate(texte.splitlines(), start=1):
            trouvailles += [Trouvaille(relatif, numero, m) for m in _motifs(ligne, autorises)]
    return trouvailles
