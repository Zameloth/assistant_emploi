"""Génération de la liste interdite depuis le Dépôt emploi.

La liste contient des données personnelles : elle n'est écrite que hors du dépôt.
"""

import re
import unicodedata
from pathlib import Path

import yaml

MACROS_PROFIL = ("nom", "name", "email", "phone", "address")
LONGUEUR_MIN = 3


def normaliser(texte: str) -> str:
    """Minuscules, sans accents, alphanumérique seulement (espaces et ponctuation retirés)."""
    sans_accents = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", sans_accents.lower())


def _entrees_profil(profil: Path) -> list[str]:
    texte = profil.read_text(encoding="utf-8")
    macros = "|".join(MACROS_PROFIL)
    appel = rf"\\(?:{macros})\{{([^{{}}]+)\}}"
    definition = rf"\\(?:re)?newcommand\{{\\(?:{macros})\}}\{{([^{{}}]+)\}}"
    return re.findall(appel, texte) + re.findall(definition, texte)


def _entreprises_dossiers(candidatures: Path) -> list[str]:
    """Noms des dossiers `<Entreprise>_<AAAA-MM-JJ>`, sans la date."""
    return [
        re.sub(r"_\d{4}-\d{2}-\d{2}$", "", d.name) for d in candidatures.iterdir() if d.is_dir()
    ]


def _entreprises_inventaire(inventaire: Path) -> list[str]:
    """Première cellule des lignes de tableau, texte des puces avant `:` ou ` - `."""
    entrees: list[str] = []
    for ligne in inventaire.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if ligne.startswith("|"):
            cellules = [c.strip() for c in ligne.strip("|").split("|")]
            if cellules and not re.fullmatch(r"[-:\s]*", cellules[0]):
                entrees.append(cellules[0])
        elif re.match(r"[-*]\s", ligne):
            texte = re.split(r"\s[-—–]\s|:", ligne[2:], maxsplit=1)[0]
            entrees.append(texte.replace("*", "").replace("`", ""))
    return entrees


def _contacts_suivi(suivi: Path) -> list[str]:
    """Noms, emails et téléphones des `contacts` d'un `suivi.yaml`, quelle que soit leur forme."""
    try:
        donnees = yaml.safe_load(suivi.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return []
    contacts = donnees.get("contacts") if isinstance(donnees, dict) else None
    entrees: list[str] = []
    for contact in contacts or []:
        if isinstance(contact, str):
            entrees.append(contact)
        elif isinstance(contact, dict):
            entrees += [str(v) for v in contact.values() if isinstance(v, str | int)]
    return entrees


def generer(depot: Path) -> list[str]:
    """Entrées normalisées interdites, dédoublonnées et triées."""
    brutes: list[str] = []
    profil = depot / "profil.tex"
    if profil.is_file():
        brutes += _entrees_profil(profil)
    candidatures = depot / "Candidatures"
    if candidatures.is_dir():
        brutes += _entreprises_dossiers(candidatures)
        for suivi in candidatures.glob("*/suivi.yaml"):
            brutes += _contacts_suivi(suivi)
    inventaire = depot / "INVENTAIRE.md"
    if inventaire.is_file():
        brutes += _entreprises_inventaire(inventaire)
    normalisees = {normaliser(brute) for brute in brutes}
    return sorted(e for e in normalisees if len(e) >= LONGUEUR_MIN)
