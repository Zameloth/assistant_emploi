"""Le rattachement d'un email à une Candidature par des règles, sans LLM."""

import re
from dataclasses import dataclass
from datetime import date

from assistant_emploi.depot.fichiers import SuiviCandidature
from assistant_emploi.texte import normaliser_pour_comparaison


@dataclass(frozen=True)
class Cible:
    """Une Candidature à laquelle un email peut se rattacher."""

    dossier: str
    entreprise: str
    entreprise_normalisee: str
    suivi: SuiviCandidature

    @property
    def adresses(self) -> frozenset[str]:
        return frozenset(c.email.lower() for c in self.suivi.contacts if c.email)

    @property
    def date_envoi(self) -> date | None:
        return self.suivi.envoi.date if self.suivi.envoi else None


DOMAINES_PUBLICS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "outlook.fr",
        "hotmail.com",
        "hotmail.fr",
        "live.com",
        "live.fr",
        "yahoo.com",
        "yahoo.fr",
        "icloud.com",
        "me.com",
        "proton.me",
        "protonmail.com",
        "orange.fr",
        "free.fr",
        "sfr.fr",
        "laposte.net",
        "wanadoo.fr",
    }
)
"""Les messageries publiques : leur domaine ne désigne aucune entreprise."""


def rattacher_par_regles(
    adresses: list[str], objet: str | None, cibles: list[Cible]
) -> list[Cible]:
    """Les Candidatures que les règles désignent, de la plus sûre à la moins sûre : la première
    règle qui en trouve gagne. Le nom de l'entreprise ne compte que dans l'`objet` (`None` : la
    règle est écartée, pour les emails envoyés, rattachés par leur seul destinataire). Une
    seule : le message lui est rattaché ; plusieurs : elles restent à départager ; aucune : les
    règles ne suffisent pas."""
    adresses = [a.lower() for a in adresses]
    mots = f" {' '.join(re.findall(r'[a-z0-9]+', normaliser_pour_comparaison(objet or '')))} "
    regles = (
        lambda cible: _par_contact(adresses, cible),
        lambda cible: _par_domaine(adresses, cible),
        lambda cible: objet is not None and _par_nom(mots, cible),
    )
    for regle in regles:
        trouvees = [cible for cible in cibles if regle(cible)]
        if trouvees:
            return trouvees
    return []


def _par_contact(adresses: list[str], cible: Cible) -> bool:
    """Une adresse est celle d'un contact noté dans le `suivi.yaml`."""
    return bool(cible.adresses & set(adresses))


def _par_domaine(adresses: list[str], cible: Cible) -> bool:
    """Le domaine d'une adresse porte le nom de l'entreprise (`talents.cobaltix.fr`) ou est
    celui d'un contact du suivi."""
    nom = "".join(cible.entreprise_normalisee.split())
    domaines_contacts = {_domaine(a) for a in cible.adresses} - DOMAINES_PUBLICS
    for adresse in adresses:
        domaine = _domaine(adresse)
        if domaine in DOMAINES_PUBLICS:
            continue
        etiquettes = {e.replace("-", "") for e in domaine.split(".")}
        if (nom and nom in etiquettes) or domaine in domaines_contacts:
            return True
    return False


def _par_nom(mots: str, cible: Cible) -> bool:
    """Le nom normalisé de l'entreprise (cache des Candidatures) figure dans l'objet, mot pour
    mot."""
    nom = cible.entreprise_normalisee
    return len(nom) >= 3 and f" {nom} " in mots


def _domaine(adresse: str) -> str:
    return adresse.rpartition("@")[2]
