"""Génération de la liste interdite depuis le Dépôt emploi.

La liste contient des données personnelles : elle n'est écrite que hors du dépôt.

Trois sortes d'entrées, normalisées (minuscules, sans accents) :
- `mots` : noms, entreprises, ville ; comparés par frontières de mots (« forma » ne correspond pas à
  « formation ») ;
- `compacts` : emails, URL ; comparés sur le texte compacté (sans séparateurs) ;
- `telephones` : chiffres au format national, reconnus aussi en `+33` / `0033`.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PROFIL = Path("lettre_motivation") / "profil.tex"
INVENTAIRE = Path("Candidatures") / "INVENTAIRE.md"
LONGUEUR_MIN = 3

MACROS_MOTS = ("nom", "villeperso")
MACROS_COMPACTS = ("email", "linkedin", "github")
MACROS_TELEPHONE = ("telephone",)


def _sans_accents(texte: str) -> str:
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()


def compacter(texte: str) -> str:
    """Minuscules, sans accents, alphanumérique seulement."""
    return re.sub(r"[^a-z0-9]", "", _sans_accents(texte))


def mots(texte: str) -> list[str]:
    """Mots alphanumériques en minuscules, sans accents."""
    return re.findall(r"[a-z0-9]+", _sans_accents(texte))


def _telephone_national(numero: str) -> str | None:
    chiffres = re.sub(r"\D", "", re.sub(r"\(0\)", "", numero))
    if chiffres.startswith("0033"):
        chiffres = "0" + chiffres[4:]
    elif chiffres.startswith("33") and len(chiffres) == 11:
        chiffres = "0" + chiffres[2:]
    return chiffres if len(chiffres) == 10 and chiffres.startswith("0") else None


@dataclass
class ListeInterdite:
    mots: set[str] = field(default_factory=set)
    compacts: set[str] = field(default_factory=set)
    telephones: set[str] = field(default_factory=set)
    avertissements: list[str] = field(default_factory=list)

    def ajouter_mots(self, texte: str) -> bool:
        entree = compacter(texte)
        if len(entree) < LONGUEUR_MIN:
            return False
        self.mots.add(entree)
        return True

    def ajouter_compact(self, texte: str) -> bool:
        entree = compacter(re.sub(r"^\w+://(www\.)?", "", texte.strip()))
        if len(entree) < LONGUEUR_MIN:
            return False
        self.compacts.add(entree)
        return True

    def ajouter_telephone(self, texte: str) -> bool:
        national = _telephone_national(texte)
        if national is None:
            return False
        self.telephones.add(national)
        return True

    def tolerer(self, identite_publique: str) -> None:
        """Retire les entrées compactes contenues dans une identité déjà publique.

        Typiquement l'URL du remote du dépôt public : le compte GitHub du Profil le possède,
        donc ses liens (`github.com/<compte>/<dépôt>/issues/…`) ne révèlent rien.
        """
        publique = compacter(identite_publique)
        self.compacts = {e for e in self.compacts if e not in publique}

    def lignes(self) -> list[str]:
        return (
            [f"mot {e}" for e in sorted(self.mots)]
            + [f"compact {e}" for e in sorted(self.compacts)]
            + [f"telephone {e}" for e in sorted(self.telephones)]
        )

    def contient(self, ligne: str) -> bool:
        return self._mot_present(ligne) or self._compact_present(ligne) or self._tel_present(ligne)

    def _mot_present(self, ligne: str) -> bool:
        if not self.mots:
            return False
        mots_ligne = mots(ligne)
        longueur_max = max(map(len, self.mots))
        for debut in range(len(mots_ligne)):
            cumul = ""
            for mot in mots_ligne[debut:]:
                cumul += mot
                if cumul in self.mots:
                    return True
                if len(cumul) > longueur_max:
                    break
        return False

    def _compact_present(self, ligne: str) -> bool:
        compacte = compacter(ligne)
        return any(entree in compacte for entree in self.compacts)

    def _tel_present(self, ligne: str) -> bool:
        chiffres = re.sub(r"\D", "", ligne.replace("(0)", ""))
        for national in self.telephones:
            reste = national[1:]
            if any(f in chiffres for f in (national, "33" + reste, "0033" + reste)):
                return True
        return False


def _valeurs_macros(texte: str, macros: tuple[str, ...]) -> list[str]:
    noms = "|".join(macros)
    return re.findall(rf"\\(?:re)?newcommand\{{\\(?:{noms})\}}\{{([^{{}}]+)\}}", texte)


def _lire_profil(profil: Path, liste: ListeInterdite) -> int:
    texte = profil.read_text(encoding="utf-8")
    ajoutees = 0
    for nom in _valeurs_macros(texte, ("nom",)):
        ajoutees += liste.ajouter_mots(nom)
        jetons = nom.split()
        if len(jetons) > 1:  # nom de famille seul ; le prénom seul ferait trop de faux positifs
            ajoutees += liste.ajouter_mots(jetons[-1])
    for ville in _valeurs_macros(texte, ("villeperso",)):
        ajoutees += liste.ajouter_mots(ville)
    for valeur in _valeurs_macros(texte, MACROS_COMPACTS):
        ajoutees += liste.ajouter_compact(valeur)
    for numero in _valeurs_macros(texte, MACROS_TELEPHONE):
        ajoutees += liste.ajouter_telephone(numero)
    return ajoutees


def _entreprises_inventaire(inventaire: Path) -> list[str]:
    """Première cellule des lignes du tableau (hors en-tête), sans sa parenthèse, et puces."""
    lignes = [ligne.strip() for ligne in inventaire.read_text(encoding="utf-8").splitlines()]
    entrees: list[str] = []
    for i, ligne in enumerate(lignes):
        if ligne.startswith("|"):
            suivante = lignes[i + 1] if i + 1 < len(lignes) else ""
            if re.fullmatch(r"[|\-:\s]+", ligne) or re.fullmatch(r"[|\-:\s]+", suivante):
                continue  # séparateur, ou en-tête (suivi du séparateur)
            cellule = ligne.strip("|").split("|")[0]
            entrees.append(re.sub(r"\([^)]*\)", "", cellule).replace("*", "").strip())
        elif re.match(r"[-*]\s", ligne):
            texte = re.split(r"\s[-—–]\s|:", ligne[2:], maxsplit=1)[0]
            entrees.append(re.sub(r"\([^)]*\)", "", texte).replace("*", "").replace("`", ""))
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
            entrees += [
                str(v)
                for v in contact.values()
                if isinstance(v, str | int) and not isinstance(v, bool)
            ]
    return entrees


def _ajouter_contact(liste: ListeInterdite, valeur: str) -> None:
    if "@" in valeur:
        liste.ajouter_compact(valeur)
    elif not liste.ajouter_telephone(valeur):
        liste.ajouter_mots(valeur)


def generer(depot: Path) -> ListeInterdite:
    """Liste interdite du Dépôt emploi ; les sources manquantes ou vides sont des avertissements."""
    liste = ListeInterdite()

    profil = depot / PROFIL
    if not profil.is_file():
        liste.avertissements.append(f"{PROFIL.name} introuvable ({PROFIL})")
    elif _lire_profil(profil, liste) == 0:
        liste.avertissements.append(f"{PROFIL.name} ne donne aucune entrée (macros attendues ?)")

    candidatures = depot / "Candidatures"
    dossiers = [d for d in candidatures.iterdir() if d.is_dir()] if candidatures.is_dir() else []
    entreprises = sum(
        liste.ajouter_mots(re.sub(r"_\d{4}-\d{2}-\d{2}$", "", d.name)) for d in dossiers
    )
    if not entreprises:
        liste.avertissements.append("aucun dossier dans Candidatures/")
    for dossier in dossiers:
        suivi = dossier / "suivi.yaml"
        if suivi.is_file():
            for valeur in _contacts_suivi(suivi):
                _ajouter_contact(liste, valeur)

    inventaire = depot / INVENTAIRE
    if not inventaire.is_file():
        liste.avertissements.append(f"{INVENTAIRE.name} introuvable ({INVENTAIRE})")
    elif not sum(liste.ajouter_mots(e) for e in _entreprises_inventaire(inventaire)):
        liste.avertissements.append(f"{INVENTAIRE.name} ne donne aucune entrée")
    return liste
