"""Import des Candidatures passées (#48) depuis `Candidatures/INVENTAIRE.md` du Dépôt emploi.

    python -m assistant_emploi.suivi.import_candidatures --dry-run   # affiche le plan
    python -m assistant_emploi.suivi.import_candidatures             # l'exécute

Lit le Dépôt emploi et écrit par le service Dépôt (`DEPOT_API_URL`), seul écrivain (ADR 0001),
en un seul commit. Chaque ligne de l'inventaire devient un `suivi.yaml` « envoyée », drapeau
`importee`, Source de l'Envoi « inconnue » ; puis les règles : refus → « refusée », Envoi d'au
moins `sans_reponse_jours` (attentes.yaml) → « sans réponse » sans Suggestion, daté comme si le
délai avait couru ; profil transmis → événement daté. Le refus, de date inconnue, est daté du
jour de l'import avec une note. L'intitulé et la Source de l'Offre viennent de `annonce.md`.
Seuls les dossiers sans suffixe de date sont renommés (`<nom>_<date d'Envoi>`).

Une ligne sans dossier, un dossier sans ligne ou une ligne illisible : le plan le dit et
l'exécution réelle refuse de partir (code 1). Une ligne sans dossier ni date n'est pas importée,
sans bloquer. Un dossier créé par l'assistant (`suivi.yaml` sans le drapeau) n'est jamais
rapproché d'une ligne. Idempotente : un dossier dont le `suivi.yaml` porte le drapeau est
« déjà importé » et n'est jamais réécrit ; relancée sur un Dépôt importé, elle n'écrit rien.
"""

import argparse
import datetime as dt
import re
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
from assistant_emploi.evaluation.annonces import (
    cle_de_nom,
    date_du_dossier,
    intitule_de,
    sans_date_du_dossier,
    sans_precision,
    source_de,
)
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.suivi.etats import LIBELLES_ETAT, EtatCandidature, appliquer_transition
from assistant_emploi.texte import sans_accents_minuscules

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
    """Ce que l'import ferait : le `--dry-run` l'affiche, l'exécution réelle l'applique s'il
    n'est pas bloqué."""

    imports: list[CandidatureImportee] = field(default_factory=list)
    """Les Candidatures à importer, chacune avec son dossier, son renommage et son suivi."""
    deja_importees: list[str] = field(default_factory=list)
    """Les dossiers dont le `suivi.yaml` porte déjà le drapeau `importee` : laissés tels quels."""
    ecarts: list[str] = field(default_factory=list)
    """Ce qui mérite l'œil de l'utilisateur sans bloquer l'import."""
    non_importables: list[str] = field(default_factory=list)
    """Les lignes sans dossier ni date : ni importées, ni bloquantes (décision de l'utilisateur)."""
    anomalies: list[str] = field(default_factory=list)
    """Ce qui empêche l'import réel de partir : il faut corriger l'inventaire ou les dossiers."""

    @property
    def bloque(self) -> bool:
        return bool(self.anomalies)

    def texte(self) -> str:
        """Le plan lisible : renommages, états, dates, écarts et anomalies."""
        nb = len(self.imports)
        lignes = [f"{nb} Candidature{'s' if nb > 1 else ''} à importer :"] if nb else []
        for importee in sorted(self.imports, key=lambda i: i.dossier):
            lignes.append(f"  {_resume(importee)}")
        if self.deja_importees:
            lignes.append(f"Déjà importées, laissées telles quelles : {len(self.deja_importees)}")
            lignes += [f"  {dossier}" for dossier in sorted(self.deja_importees)]
        if self.non_importables:
            lignes.append("Non importables (sans dossier ni date) :")
            lignes += [f"  {ligne}" for ligne in self.non_importables]
        if self.ecarts:
            lignes.append("Écarts à vérifier (ils n'empêchent pas l'import) :")
            lignes += [f"  {ecart}" for ecart in self.ecarts]
        if self.anomalies:
            lignes.append("Anomalies (l'import réel refusera de partir) :")
            lignes += [f"  {anomalie}" for anomalie in self.anomalies]
        return "\n".join(lignes)


def _resume(importee: CandidatureImportee) -> str:
    """Une ligne du plan : renommage, état, dates, puis l'intitulé et la Source de l'Offre lus
    dans `annonce.md`, à vérifier avant une écriture qui ne sera jamais refaite."""
    suivi = importee.suivi
    nom = importee.dossier
    if importee.renommer_en:
        nom += f" → {importee.renommer_en}"
    details = [LIBELLES_ETAT[suivi.etat].lower()]
    if suivi.envoi is not None:
        details.append(f"Envoi le {suivi.envoi.date.isoformat()}")
    details += [
        f"profil transmis le {e.date.isoformat()}"
        for e in suivi.evenements
        if e.type == "profil_transmis"
    ]
    offre = f"« {suivi.offre.intitule} », Source de l'Offre {suivi.offre.source}"
    return f"{nom} : {', '.join(details)} ; {offre}"


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
INTITULE_INCONNU = "Intitulé inconnu"
NOTE_REFUS = "date inconnue, importée"
"""Le refus d'une Candidature passée est daté du jour de l'import : sa vraie date est inconnue."""
_NOM_DE_FICHIER = re.compile(r"[\w.-]+")
_SANS_VARIANTE = {"non", "aucune", "inconnue", "?", "-"}


def _normaliser(texte: str) -> str:
    """Sans accents, en minuscules, espaces réduits."""
    return " ".join(sans_accents_minuscules(texte).split())


def _offre(entreprise: str, annonce: str | None) -> OffreSuivie:
    """L'Offre de la Candidature : l'intitulé (premier titre, sans « — Entreprise ») et la
    Source de son `annonce.md` s'il en a un ; sinon inconnus."""
    return OffreSuivie(
        intitule=intitule_de(annonce or "", entreprise) or INTITULE_INCONNU,
        entreprise=entreprise,
        source=source_de(annonce or "") or SOURCE_INCONNUE,
    )


def _variante_cv(cellule: str) -> str | None:
    """La Variante CV exacte de la cellule : un nom de fichier seul (`cv_fr_data`), ou tout ce
    que son hash identifie (`cv_fr_ml (hash …)`, `cv_fr_ml v2 (hash …)` donne `cv_fr_ml`). Un
    rapprochement (« ≈ », où qu'il soit), plusieurs noms, « non » ou du texte libre n'en
    donnent pas."""
    if "≈" in cellule:
        return None
    nom = sans_precision(cellule).strip("` ")
    if _NOM_DE_FICHIER.fullmatch(nom):
        return None if _normaliser(nom) in _SANS_VARIANTE else nom
    premier = nom.split()[0].strip("`") if nom.split() else ""
    if "hash" in _normaliser(cellule) and _NOM_DE_FICHIER.fullmatch(premier):
        return premier
    return None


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
        entreprise = sans_precision(entreprise)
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
    normalisé, sans le suffixe de date), et ce qui empêche ou mérite l'œil de l'utilisateur. Un
    dossier qui a déjà un `suivi.yaml` est déjà importé (ou créé par l'assistant) : jamais
    réécrit."""
    plan = PlanImport()
    if passees.inventaire is None:
        plan.anomalies.append(f"{CANDIDATURES}/{INVENTAIRE} introuvable")
        return plan
    rapproches: set[str] = set()
    dates_ecartees: list[DossierExistant] = []
    profils_avant_envoi: list[str] = []
    for ligne in lire_inventaire(passees.inventaire):
        cle = cle_de_nom(ligne.entreprise)
        candidats = [
            d
            for d in passees.dossiers
            if d.nom not in rapproches
            and (d.importee or not d.suivi)
            and cle_de_nom(sans_date_du_dossier(d.nom)) == cle
        ]
        if len(candidats) > 1:
            candidats = [d for d in candidats if _date_iso(d.nom) == ligne.date] or candidats
        if not candidats and _normaliser(ligne.date) == "inconnue":
            plan.non_importables.append(f"{ligne.entreprise} : ni dossier ni date, non importée")
            continue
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
        if _ecart_de_date(dossier):
            dates_ecartees.append(dossier)
        profils_avant_envoi += _profils_transmis_avant_l_envoi(importee)
    plan.ecarts += _ecarts_de_date(dates_ecartees) + profils_avant_envoi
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
    echeance = envoi.date + dt.timedelta(days=sans_reponse_jours)
    if _refus(statut):
        etat = appliquer_transition(etat, "refusee")
        evenements.append(
            Evenement(date=aujourd_hui, type="changement_etat", vers=etat, note=NOTE_REFUS)
        )
    elif echeance <= aujourd_hui:
        # Daté comme si le délai avait couru : le jour où la Suggestion serait née.
        etat = appliquer_transition(etat, "sans_reponse")
        evenements.append(Evenement(date=echeance, type="changement_etat", vers=etat))
    return CandidatureImportee(
        dossier=dossier.nom,
        renommer_en=(
            None if date_du_dossier(dossier.nom) else f"{dossier.nom}_{envoi.date.isoformat()}"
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


def _refus(statut: str) -> bool:
    """Un refus affirmé : le statut, ou l'un des segments qui suivent un profil transmis (entre
    virgules ou points-virgules), commence par « refus » et ne s'interroge pas (« refus ? »).
    « pas encore de refus » ou « ni réponse ni refus » ne commencent pas par « refus »."""
    segments = [s.strip() for s in re.split(r"[,;]", statut)]
    if not statut.startswith("profil transmis"):
        segments = segments[:1]
    return any(s.startswith("refus") and "?" not in s for s in segments)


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


def _ecarts_de_date(dossiers: list[DossierExistant]) -> list[str]:
    """Les écarts nom / premier commit ; ceux des dossiers arrivés le même jour (un ajout
    groupé, où la date du commit ne dit rien de l'Envoi) tiennent en une ligne."""
    par_jour: dict[dt.date | None, list[DossierExistant]] = {}
    for dossier in dossiers:
        par_jour.setdefault(dossier.premier_commit, []).append(dossier)
    groupes = [
        f"{len(groupe)} dossiers ont leur premier commit le {jour.isoformat()} (ajout groupé),"
        f" noms gardés : {', '.join(sorted(d.nom for d in groupe))}"
        for jour, groupe in par_jour.items()
        if jour is not None and len(groupe) > 1
    ]
    seuls = [
        ecart
        for groupe in par_jour.values()
        if len(groupe) == 1 and (ecart := _ecart_de_date(groupe[0]))
    ]
    return groupes + seuls


def _ecart_de_date(dossier: DossierExistant) -> str | None:
    """L'écart entre la date du nom d'un dossier daté et celle de son premier commit : le nom
    est gardé, l'écart signalé."""
    date_du_nom = date_du_dossier(dossier.nom)
    if date_du_nom is None or dossier.premier_commit in (None, date_du_nom):
        return None
    return (
        f"{dossier.nom} : date du nom {date_du_nom.isoformat()}, premier commit le"
        f" {dossier.premier_commit.isoformat()} (nom gardé)"
    )


def _profils_transmis_avant_l_envoi(importee: CandidatureImportee) -> list[str]:
    envoi = importee.suivi.envoi
    return [
        f"{importee.dossier} : profil transmis le {e.date.isoformat()}, avant l'Envoi du"
        f" {envoi.date.isoformat()}"
        for e in importee.suivi.evenements
        if envoi and e.type == "profil_transmis" and e.date < envoi.date
    ]


def _date_iso(dossier: str) -> str | None:
    jour = date_du_dossier(dossier)
    return jour.isoformat() if jour else None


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
    poussee = depot.importer_candidatures(plan.imports)
    nb = len(plan.imports)
    importees = f"{nb} Candidature{'s importées' if nb > 1 else ' importée'} en un commit"
    if poussee:
        print(f"{importees}.")
    else:
        print(
            f"{importees}, pas encore poussé : il attend la synchronisation suivante du service"
            " Dépôt (voir ses journaux)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
