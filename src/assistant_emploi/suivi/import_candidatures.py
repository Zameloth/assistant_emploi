"""Import des Candidatures passées (#48) depuis `Candidatures/INVENTAIRE.md` du Dépôt emploi.

    python -m assistant_emploi.suivi.import_candidatures --dry-run   # affiche le plan
    python -m assistant_emploi.suivi.import_candidatures             # l'exécute

Lit le Dépôt emploi et écrit par le service Dépôt (`DEPOT_API_URL`), seul écrivain (ADR 0001),
en un seul commit. Chaque ligne de l'inventaire devient un `suivi.yaml` « envoyée », drapeau
`importee`, Source de l'Envoi « inconnue » ; puis les règles : refus → « refusée », Envoi d'au
moins `sans_reponse_jours` (attentes.yaml) → « sans réponse » sans Suggestion, profil transmis →
événement daté. Seuls les dossiers sans suffixe de date sont renommés (`<nom>_<date d'Envoi>`).

Une ligne sans dossier, un dossier sans ligne ou une ligne illisible : le plan le dit et
l'exécution réelle refuse de partir (code 1). Idempotente : un dossier qui a déjà un
`suivi.yaml` est « déjà importé » et n'est jamais réécrit ; relancée sur un Dépôt importé, elle
n'écrit rien.
"""

import argparse
import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field

from assistant_emploi.config import Settings
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie, SuiviCandidature
from assistant_emploi.depot.port import (
    CANDIDATURES,
    INVENTAIRE,
    CandidatureImportee,
    CandidaturesPassees,
    Depot,
    DossierExistant,
)
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.suivi.etats import LIBELLES_ETAT, EtatCandidature, appliquer_transition

SOURCE_INCONNUE = "inconnue"
"""La Source d'un Envoi importé : l'inventaire ne la donne pas (GLOSSARY.md, Source)."""


@dataclass(frozen=True)
class LigneInventaire:
    """Une ligne du tableau de `INVENTAIRE.md`, cellules brutes (Lettre et annonce.md ignorées)."""

    entreprise: str
    date: str
    variante_cv: str
    statut: str


class _Anomalie(ValueError):
    """Une ligne que l'import ne sait pas lire sans inventer : elle bloque l'exécution."""


@dataclass
class PlanImport:
    imports: list[CandidatureImportee] = field(default_factory=list)
    deja_importees: list[str] = field(default_factory=list)
    ecarts: list[str] = field(default_factory=list)
    """Ce qui mérite l'œil de Théo sans bloquer l'import."""
    anomalies: list[str] = field(default_factory=list)

    @property
    def bloque(self) -> bool:
        return bool(self.anomalies)

    def texte(self) -> str:
        """Le plan lisible : renommages, états, dates, écarts et anomalies."""
        nb = len(self.imports)
        lignes = [f"{nb} Candidature{'s' if nb > 1 else ''} à importer :"]
        for importee in sorted(self.imports, key=lambda i: i.dossier):
            lignes.append(f"  {_resume(importee)}")
        if self.deja_importees:
            lignes.append(f"Déjà importées, laissées telles quelles : {len(self.deja_importees)}")
            lignes += [f"  {dossier}" for dossier in sorted(self.deja_importees)]
        if self.ecarts:
            lignes.append("Écarts à vérifier (ils n'empêchent pas l'import) :")
            lignes += [f"  {ecart}" for ecart in self.ecarts]
        if self.anomalies:
            lignes.append("Anomalies (l'import réel refusera de partir) :")
            lignes += [f"  {anomalie}" for anomalie in self.anomalies]
        return "\n".join(lignes)


def _resume(importee: CandidatureImportee) -> str:
    suivi = importee.suivi
    assert suivi.envoi is not None
    nom = importee.dossier
    if importee.renommer_en:
        nom += f" → {importee.renommer_en}"
    details = [LIBELLES_ETAT[suivi.etat].lower(), f"Envoi le {suivi.envoi.date.isoformat()}"]
    details += [
        f"profil transmis le {e.date.isoformat()}"
        for e in suivi.evenements
        if e.type == "profil_transmis"
    ]
    return f"{nom} : {', '.join(details)}"


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _normaliser(texte: str) -> str:
    """Minuscules, sans accents ni espaces superflus."""
    sans_accents = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return " ".join(sans_accents.lower().split())


_SUFFIXE_DE_DATE = re.compile(r"_(\d{4}-\d{2}-\d{2})$")


def _date_du_nom(dossier: str) -> str | None:
    trouve = _SUFFIXE_DE_DATE.search(dossier)
    return trouve[1] if trouve else None


def _sans_date(dossier: str) -> str:
    return _SUFFIXE_DE_DATE.sub("", dossier)


def _cle(nom: str) -> str:
    """Le nom réduit à ses lettres et chiffres : `Atelier Nébulon` et `atelier_nebulon` se
    rejoignent."""
    return re.sub(r"[^a-z0-9]", "", _normaliser(nom))


INTITULE_INCONNU = "Intitulé inconnu"
_TITRE_ANNONCE = re.compile(r"^#\s+(?P<intitule>.+?)(?:\s+[—–-]\s+.*)?\s*$", re.MULTILINE)
_SOURCE_ANNONCE = re.compile(r"^\**Source\**\s*:\s*(?P<source>.+?)\s*$", re.MULTILINE)
_NOM_DE_FICHIER = re.compile(r"[\w.-]+")
_SANS_VARIANTE = {"non", "aucune", "inconnue", "?", "-"}


def _offre(entreprise: str, annonce: str | None) -> OffreSuivie:
    """L'Offre de la Candidature : l'intitulé (premier titre, sans « — Entreprise ») et la
    Source de son `annonce.md` s'il en a un ; sinon inconnus."""
    titre = _TITRE_ANNONCE.search(annonce or "")
    source = _SOURCE_ANNONCE.search(annonce or "")
    return OffreSuivie(
        intitule=titre["intitule"] if titre else INTITULE_INCONNU,
        entreprise=entreprise,
        source=source["source"] if source else SOURCE_INCONNUE,
    )


def _variante_cv(cellule: str) -> str | None:
    """Le nom de la Variante CV si la cellule en donne un seul (`cv_fr_data.tex`) ; le texte
    libre, « non » ou « ? » n'en donnent pas."""
    nom = cellule.strip("` ")
    if _normaliser(nom) in _SANS_VARIANTE or not _NOM_DE_FICHIER.fullmatch(nom):
        return None
    return nom


def lire_inventaire(texte: str) -> list[LigneInventaire]:
    """Les lignes du tableau à six colonnes (Entreprise, Date, annonce.md, Lettre, Variante CV,
    Statut), sans l'en-tête ni la ligne de séparation."""
    lignes = []
    for brute in texte.splitlines():
        if not brute.strip().startswith("|"):
            continue
        cellules = [c.strip() for c in brute.strip().strip("|").split("|")]
        if len(cellules) != 6 or cellules[0] == "Entreprise" or set(cellules[0]) <= set("-: "):
            continue
        entreprise, date, _annonce, _lettre, variante, statut = cellules
        lignes.append(LigneInventaire(entreprise, date, variante, statut))
    return lignes


def planifier_import(
    passees: CandidaturesPassees,
    annonces: dict[str, str],
    *,
    sans_reponse_jours: int,
    aujourd_hui: dt.date,
) -> PlanImport:
    """Le plan d'import : chaque ligne de l'inventaire rapprochée de son dossier (nom
    normalisé, sans le suffixe de date), et ce qui empêche ou mérite l'œil de Théo. Un dossier
    qui a déjà un `suivi.yaml` est déjà importé (ou créé par l'assistant) : jamais réécrit."""
    plan = PlanImport()
    if passees.inventaire is None:
        plan.anomalies.append(f"{CANDIDATURES}/{INVENTAIRE} introuvable")
        return plan
    rapproches: set[str] = set()
    for ligne in lire_inventaire(passees.inventaire):
        candidats = [
            d
            for d in passees.dossiers
            if d.nom not in rapproches and _cle(_sans_date(d.nom)) == _cle(ligne.entreprise)
        ]
        if len(candidats) > 1:
            candidats = [d for d in candidats if _date_du_nom(d.nom) == ligne.date] or candidats
        if not candidats:
            plan.anomalies.append(f"ligne de l'inventaire sans dossier : {ligne.entreprise}")
            continue
        if len(candidats) > 1:
            plan.anomalies.append(
                f"ligne de l'inventaire ambiguë, plusieurs dossiers possibles : {ligne.entreprise}"
                f" ({', '.join(d.nom for d in candidats)})"
            )
            continue
        [dossier] = candidats
        rapproches.add(dossier.nom)
        if dossier.suivi:
            plan.deja_importees.append(dossier.nom)
            continue
        try:
            importee = _importer(
                ligne,
                dossier,
                annonces.get(dossier.nom),
                sans_reponse_jours=sans_reponse_jours,
                aujourd_hui=aujourd_hui,
            )
        except _Anomalie as anomalie:
            plan.anomalies.append(str(anomalie))
            continue
        plan.imports.append(importee)
        if ecart := _ecart_de_date(dossier):
            plan.ecarts.append(ecart)
    plan.anomalies += [
        f"dossier sans ligne dans l'inventaire : {d.nom}"
        for d in passees.dossiers
        if d.nom not in rapproches and not d.suivi
    ]
    return plan


def _importer(
    ligne: LigneInventaire,
    dossier: DossierExistant,
    annonce: str | None,
    *,
    sans_reponse_jours: int,
    aujourd_hui: dt.date,
) -> CandidatureImportee:
    """La Candidature importée « envoyée », puis les règles : refus connu (« refus… », ou un
    profil transmis suivi d'un refus) → « refusée » ;
    Envoi d'au moins `sans_reponse_jours` → « sans réponse » ; profil transmis → événement."""
    envoi = Envoi(date=_jour_d_envoi(ligne, dossier), source=SOURCE_INCONNUE)
    statut = _normaliser(ligne.statut)
    evenements = [
        Evenement(date=envoi.date, type="changement_etat", vers="envoyee"),
        Evenement(date=envoi.date, type="envoi"),
    ]
    if statut.startswith("profil transmis"):
        jour = _DATE.search(ligne.statut)
        if jour is None:
            raise _Anomalie(
                f"date du profil transmis absente pour {ligne.entreprise} : « {ligne.statut} »"
            )
        evenements.append(
            Evenement(
                date=dt.date.fromisoformat(jour[0]), type="profil_transmis", note=ligne.statut
            )
        )
    elif not statut.startswith(("refus", "sans reponse")):
        raise _Anomalie(f"statut illisible pour {ligne.entreprise} : « {ligne.statut} »")
    etat: EtatCandidature = "envoyee"
    if statut.startswith("refus") or (statut.startswith("profil transmis") and "refus" in statut):
        etat = appliquer_transition(etat, "refusee")
    elif envoi.date + dt.timedelta(days=sans_reponse_jours) <= aujourd_hui:
        etat = appliquer_transition(etat, "sans_reponse")
    if etat != "envoyee":
        evenements.append(Evenement(date=aujourd_hui, type="changement_etat", vers=etat))
    return CandidatureImportee(
        dossier=dossier.nom,
        renommer_en=(
            None if _date_du_nom(dossier.nom) else f"{dossier.nom}_{envoi.date.isoformat()}"
        ),
        suivi=SuiviCandidature(
            etat=etat,
            offre=_offre(ligne.entreprise, annonce),
            variante_cv=_variante_cv(ligne.variante_cv),
            drapeaux=["importee"],
            envoi=envoi,
            evenements=evenements,
        ),
    )


def _jour_d_envoi(ligne: LigneInventaire, dossier: DossierExistant) -> dt.date:
    """La colonne Date de l'inventaire ; « inconnue », le jour du premier commit du dossier."""
    if _normaliser(ligne.date) != "inconnue":
        try:
            return dt.date.fromisoformat(ligne.date)
        except ValueError:
            raise _Anomalie(f"date illisible pour {ligne.entreprise} : « {ligne.date} »") from None
    if dossier.premier_commit is None:
        raise _Anomalie(f"date d'Envoi introuvable (inventaire et git) : {dossier.nom}")
    return dossier.premier_commit


def _ecart_de_date(dossier: DossierExistant) -> str | None:
    """L'écart entre la date du nom d'un dossier daté et celle de son premier commit : le nom
    est gardé, l'écart signalé."""
    date_du_nom = _SUFFIXE_DE_DATE.search(dossier.nom)
    if date_du_nom is None or dossier.premier_commit is None:
        return None
    if date_du_nom[1] == dossier.premier_commit.isoformat():
        return None
    return (
        f"{dossier.nom} : date du nom {date_du_nom[1]}, premier commit le"
        f" {dossier.premier_commit.isoformat()} (nom gardé)"
    )


def main(
    argv: list[str] | None = None, *, depot: Depot | None = None, horloge: Horloge | None = None
) -> int:
    arguments = argparse.ArgumentParser(description="Import des Candidatures passées (#48)")
    arguments.add_argument(
        "--dry-run", action="store_true", help="affiche le plan sans rien écrire"
    )
    options = arguments.parse_args(argv)
    depot = depot or client_depot(Settings())
    plan = planifier_import(
        depot.candidatures_passees(),
        depot.annonces(),
        sans_reponse_jours=depot.attentes().delais.sans_reponse_jours,
        aujourd_hui=(horloge or HorlogeReelle()).aujourd_hui(),
    )
    print(plan.texte())
    if options.dry_run:
        print("Mode --dry-run : rien n'a été écrit.")
        return 1 if plan.bloque else 0
    if plan.bloque:
        print("Import refusé : corriger les anomalies (inventaire ou dossiers), puis relancer.")
        return 1
    if not plan.imports:
        print("Rien à importer.")
        return 0
    depot.importer_candidatures(plan.imports)
    nb = len(plan.imports)
    print(f"{nb} Candidature{'s importées' if nb > 1 else ' importée'} en un commit.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
