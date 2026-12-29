"""Le pré-remplissage (#95) : quel adaptateur pour l'ATS de la page, et quelles valeurs du
Dossier de candidature vont dans quels champs. Pur : le `pilote` ou l'extension (#127) inventorie
les champs de la page (`remplissage_dom.js`), applique le plan de l'adaptateur
(`fichiers_a_joindre`, puis `textes_a_saisir`), et l'app fait le bilan (`bilan_final`). Le `pilote`
et l'extension passent par ces mêmes trois fonctions.

Jamais de soumission : un adaptateur ne désigne que des champs à saisir ou des fichiers à
joindre, jamais un bouton ni un lien.
"""

import re
import unicodedata
from collections.abc import Callable, Sequence
from difflib import SequenceMatcher
from typing import Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

EtatChamp = Literal["rempli", "a_verifier", "obligatoire_non_rempli", "deja_saisi"]
"""`deja_saisi` : l'utilisateur l'avait rempli avant l'ordre, il n'a pas été touché."""

SorteChamp = Literal["texte", "long", "fichier", "choix"]
"""`texte` : un champ d'une ligne ; `long` : une zone de texte ou un éditeur riche ; `choix` :
une liste, une case ou une liste déroulante à saisie (`combobox`), jamais remplie."""


class PreRemplissageRefuse(Exception):
    """Le pré-remplissage n'est pas fait sur cette page ; le message dit pourquoi et quoi faire."""


class AtsInconnu(LookupError):
    """Aucun adaptateur pour l'ATS de la page (ni de ses iframes) : elle n'est pas touchée."""


MESSAGE_ATS_INCONNU = (
    "Le pré-remplissage ne connaît pas encore le formulaire de cette page (seulement "
    "Greenhouse) : remplissez-le vous-même depuis la vue Envoi."
)


class ReponseAPlacer(BaseModel):
    """Une Réponse du Dossier, avec sa Question de formulaire."""

    model_config = ConfigDict(frozen=True)

    question: str
    cle_ats: str | None = None
    """`<ats>:<identifiant du champ>` quand la Question a été pré-chargée depuis l'ATS."""
    texte: str
    validee: bool = False


class ValeursDuDossier(BaseModel):
    """Ce que « Pré-remplir » place : l'app en tire le plan de l'extension (#127), et l'ordre
    l'emporte au `pilote`, qui ne lit ni la base ni le Dépôt :
    champs usuels, Prétentions retenues, Réponses, et les PDF vus par le navigateur."""

    model_config = ConfigDict(frozen=True)

    prenom: str | None = None
    nom: str | None = None
    email: str | None = None
    telephone: str | None = None
    linkedin: str | None = None
    github: str | None = None
    pretentions: int | None = None
    reponses: list[ReponseAPlacer] = []
    cv: str | None = None
    """Le chemin du PDF dans le navigateur supervisé (`chemin_dans_le_navigateur`)."""
    lettre: str | None = None


class ChampDuFormulaire(BaseModel):
    """Un champ de la page, tel que l'inventaire du DOM le donne."""

    model_config = ConfigDict(frozen=True)

    index: int
    """Son rang dans l'inventaire du cadre, qui sert à le désigner pour le remplir."""
    sorte: SorteChamp
    identifiant: str | None = None
    nom: str | None = None
    libelle: str = ""
    obligatoire: bool = False
    rempli: bool = False
    """Une valeur saisie, ou un fichier joint."""
    touche: bool = False
    """L'utilisateur y a tapé pendant le pré-remplissage : il n'est plus à remplir."""

    @property
    def nomme(self) -> bool:
        """Il a un id ou un name : sa clé le retrouve même si les rangs changent."""
        return bool(self.identifiant or self.nom)

    @property
    def cle(self) -> str:
        """Ce qui le reconnaît d'un inventaire à l'autre (le rang peut changer)."""
        return self.identifiant or self.nom or f"#{self.index}"


class Consigne(BaseModel):
    """Un texte à saisir dans un champ vide."""

    model_config = ConfigDict(frozen=True)

    index: int
    cle: str
    valeur: str
    etat: Literal["rempli", "a_verifier"]


class Fichier(BaseModel):
    """Un PDF à joindre par `DOM.setFileInputFiles`."""

    model_config = ConfigDict(frozen=True)

    index: int
    cle: str
    chemin: str


class FichierPrevu(Protocol):
    """Ce que le bilan a besoin de savoir d'un fichier à joindre, d'où qu'il vienne."""

    @property
    def cle(self) -> str: ...


class ChampPreRempli(BaseModel):
    """L'état d'un champ après le pré-remplissage, montré dans la page et dans la PWA."""

    model_config = ConfigDict(frozen=True)

    index: int
    libelle: str
    etat: EtatChamp


class PreRemplissage(BaseModel):
    """Ce que « Pré-remplir » a fait dans un onglet."""

    model_config = ConfigDict(frozen=True)

    url: str
    """La page de l'onglet."""
    ats: str
    champs: list[ChampPreRempli]


class Adaptateur(Protocol):
    nom: str
    attente_apres_fichiers: float
    """Les secondes à laisser à la page après les fichiers (l'analyse du CV), avant les textes."""

    def fichiers(self, champs: list[ChampDuFormulaire], valeurs: ValeursDuDossier) -> list[Fichier]:
        """Les PDF à joindre, dans l'ordre, avant tout texte."""
        ...

    def consignes(
        self, champs: list[ChampDuFormulaire], valeurs: ValeursDuDossier
    ) -> list[Consigne]:
        """Les textes à saisir, dans l'ordre de la page."""
        ...


_REFUS = re.compile(r"(^|\.)(?P<site>linkedin|indeed|hellowork)\.[a-z.]+$")
_NOMS_REFUSES = {"linkedin": "LinkedIn", "indeed": "Indeed", "hellowork": "HelloWork"}


def reconnaitre_ats(url: str) -> Adaptateur | None:
    """L'adaptateur de l'ATS de la page, d'après son domaine (note sur les ATS, § 3) ; `None`
    pour un ATS que le pré-remplissage ne connaît pas encore. Lève `PreRemplissageRefuse` sur
    LinkedIn, Indeed et HelloWork, dont les CGU interdisent l'automatisation (#3)."""
    hote = (urlsplit(url).hostname or "").lower()
    if refus := _REFUS.search(hote):
        site = _NOMS_REFUSES[refus["site"]]
        raise PreRemplissageRefuse(
            f"Pas de pré-remplissage sur {site} (ses conditions d'utilisation l'interdisent) : "
            "remplissez le formulaire vous-même depuis la vue Envoi."
        )
    adaptateur = ADAPTATEURS_PAR_HOTE.get(hote)
    return adaptateur() if adaptateur else None


def _normaliser(libelle: str) -> str:
    texte = unicodedata.normalize("NFKC", libelle).casefold()
    texte = re.sub(r"[*✱]", " ", texte)
    texte = re.sub(r"[\s?!.:;]+$", "", " ".join(texte.split()))
    return texte.replace("’", "'")


_SEUIL_PROCHE = 0.8
_PRETENTIONS = re.compile(
    r"pr[ée]tentions?|salaire|r[ée]mun[ée]ration|salary|compensation", re.IGNORECASE
)


class Greenhouse:
    """Greenhouse (`boards`, `job-boards`, `embed/job_app`) : identité et coordonnées par
    l'identifiant des champs, Questions par leur `question_<id>` pré-chargé depuis l'API (#62),
    sinon par leur libellé. Le CV d'abord : son analyse écrase les champs déjà remplis (#18)."""

    nom = "greenhouse"
    attente_apres_fichiers = 4.0
    _USUELS = {"first_name": "prenom", "last_name": "nom", "email": "email", "phone": "telephone"}
    _FICHIERS = {"resume": "cv", "cover_letter": "lettre"}

    def fichiers(self, champs: list[ChampDuFormulaire], valeurs: ValeursDuDossier) -> list[Fichier]:
        resultat = []
        for identifiant, attribut in self._FICHIERS.items():
            chemin = getattr(valeurs, attribut)
            champ = next(
                (c for c in champs if c.sorte == "fichier" and c.identifiant == identifiant), None
            )
            if champ is not None and chemin:
                resultat.append(Fichier(index=champ.index, cle=champ.cle, chemin=chemin))
        return resultat

    def consignes(
        self, champs: list[ChampDuFormulaire], valeurs: ValeursDuDossier
    ) -> list[Consigne]:
        """Pour chaque champ à saisir, la première correspondance, de la plus sûre à la moins
        sûre : la Question pré-chargée sous cet identifiant, l'identité par l'identifiant,
        les liens et les Prétentions par le libellé, enfin la Question au libellé égal ou
        proche."""
        resultat = []
        for champ in champs:
            if champ.sorte not in ("texte", "long"):
                continue
            consigne = (
                _reponse_par_cle(champ, valeurs, self.nom)
                or self._identite(champ, valeurs)
                or _usuel_par_libelle(champ, valeurs)
                or _reponse_par_libelle(champ, valeurs)
            )
            if consigne is not None:
                resultat.append(consigne)
        return resultat

    def _identite(self, champ: ChampDuFormulaire, valeurs: ValeursDuDossier) -> Consigne | None:
        attribut = self._USUELS.get(champ.identifiant or "")
        valeur = getattr(valeurs, attribut) if attribut else None
        return (
            Consigne(index=champ.index, cle=champ.cle, valeur=valeur, etat="rempli")
            if valeur
            else None
        )


ADAPTATEURS_PAR_HOTE: dict[str, Callable[[], Adaptateur]] = {
    "boards.greenhouse.io": Greenhouse,
    "job-boards.greenhouse.io": Greenhouse,
    "boards.eu.greenhouse.io": Greenhouse,
    "job-boards.eu.greenhouse.io": Greenhouse,
}
"""Les hôtes exacts des ATS supportés. L'extension a la même liste
(`extension/src/liste-blanche.ts`, un test vérifie l'accord)."""


_MOTS_D_UN_LIEN = frozenset(
    {"profil", "profile", "url", "lien", "link", "page", "votre", "your", "de", "du", "le", "la"}
)
"""Ce qui peut entourer « LinkedIn » ou « GitHub » dans le libellé d'un champ qui attend le lien
du profil (« URL de votre profil LinkedIn ») ; tout autre mot (« How did you hear about us?
(LinkedIn, Indeed…) ») en fait une autre question."""


def _lien_demande(libelle: str) -> str | None:
    """`linkedin` ou `github` si le champ n'attend que le lien de ce profil."""
    mots = set(re.findall(r"[\w-]+", libelle))
    reseaux = mots & {"linkedin", "github"}
    if len(reseaux) == 1 and mots - reseaux <= _MOTS_D_UN_LIEN:
        return reseaux.pop()
    return None


def _usuel_par_libelle(champ: ChampDuFormulaire, valeurs: ValeursDuDossier) -> Consigne | None:
    """Les liens et les Prétentions, que les ATS posent en Questions d'une ligne."""
    libelle = _normaliser(champ.libelle)
    reseau = _lien_demande(libelle) if champ.sorte == "texte" else None
    if reseau is not None and (lien := getattr(valeurs, reseau)):
        return Consigne(index=champ.index, cle=champ.cle, valeur=lien, etat="rempli")
    if _PRETENTIONS.search(libelle) and valeurs.pretentions is not None:
        # Le format attendu (brut annuel, k€, fourchette) varie : l'utilisateur vérifie.
        return Consigne(
            index=champ.index, cle=champ.cle, valeur=str(valeurs.pretentions), etat="a_verifier"
        )
    return None


def _placer(champ: ChampDuFormulaire, reponse: ReponseAPlacer, *, certaine: bool) -> Consigne:
    """Une Réponse longue, pas encore validée, ou placée sur un libellé seulement proche est
    toujours à vérifier."""
    sure = certaine and reponse.validee and champ.sorte == "texte"
    return Consigne(
        index=champ.index,
        cle=champ.cle,
        valeur=reponse.texte,
        etat="rempli" if sure else "a_verifier",
    )


def _reponse_par_cle(
    champ: ChampDuFormulaire, valeurs: ValeursDuDossier, ats: str
) -> Consigne | None:
    """La Réponse de la Question pré-chargée depuis l'ATS sous l'identifiant du champ."""
    if not champ.identifiant:
        return None
    cle = f"{ats}:{champ.identifiant}"
    reponse = next((r for r in valeurs.reponses if r.cle_ats == cle), None)
    return _placer(champ, reponse, certaine=True) if reponse else None


def _reponse_par_libelle(champ: ChampDuFormulaire, valeurs: ValeursDuDossier) -> Consigne | None:
    """La Réponse de la Question au même libellé, sinon au libellé le plus proche (au-delà du
    seuil) : une correspondance incertaine."""
    libelle = _normaliser(champ.libelle)
    if not libelle:
        return None
    egale = next((r for r in valeurs.reponses if _normaliser(r.question) == libelle), None)
    if egale is not None:
        return _placer(champ, egale, certaine=True)
    proximite, proche = max(
        (
            (SequenceMatcher(None, _normaliser(r.question), libelle).ratio(), r)
            for r in valeurs.reponses
        ),
        default=(0.0, None),
        key=lambda paire: paire[0],
    )
    if proche is None or proximite < _SEUIL_PROCHE:
        return None
    return _placer(champ, proche, certaine=False)


def bilan(
    champs: list[ChampDuFormulaire],
    *,
    deja_saisis: list[ChampDuFormulaire],
    consignes: list[Consigne],
    fichiers: Sequence[FichierPrevu],
) -> list[ChampPreRempli]:
    """L'état de chaque champ de l'inventaire final qui en a un : laissé tel que l'utilisateur
    l'avait saisi, rempli ou à vérifier d'après sa consigne (s'il a bien reçu sa valeur),
    obligatoire et encore vide. Les autres champs, facultatifs et vides, n'en ont pas."""
    saisis = {c.cle for c in deja_saisis if c.rempli}
    prevus: dict[str, EtatChamp] = {c.cle: c.etat for c in consignes}
    prevus.update({f.cle: "rempli" for f in fichiers})
    etats = []
    for champ in champs:
        etat: EtatChamp | None = None
        if champ.cle in saisis:
            etat = "deja_saisi"
        elif champ.cle in prevus and champ.rempli:
            etat = prevus[champ.cle]
        elif champ.obligatoire and not champ.rempli:
            etat = "obligatoire_non_rempli"
        if etat is not None:
            etats.append(ChampPreRempli(index=champ.index, libelle=champ.libelle, etat=etat))
    return etats


def adaptateur_du_cadre(page: str, cadre: str) -> Adaptateur:
    """L'adaptateur du cadre du formulaire. L'URL de la page est reconnue la première : un refus
    vaut aussi pour un formulaire que LinkedIn, Indeed ou HelloWork intégrerait. Lève
    `PreRemplissageRefuse` et `AtsInconnu`."""
    reconnaitre_ats(page)
    adaptateur = reconnaitre_ats(cadre)
    if adaptateur is None:
        raise AtsInconnu(MESSAGE_ATS_INCONNU)
    return adaptateur


def fichiers_a_joindre(
    adaptateur: Adaptateur, avant: list[ChampDuFormulaire], valeurs: ValeursDuDossier
) -> list[Fichier]:
    """Les PDF à joindre, sauf là où il y en a déjà un ; `avant` : l'inventaire à l'ordre."""
    return adaptateur.fichiers([c for c in avant if not c.rempli], valeurs)


def textes_a_saisir(
    adaptateur: Adaptateur,
    avant: list[ChampDuFormulaire],
    champs: list[ChampDuFormulaire],
    valeurs: ValeursDuDossier,
) -> list[Consigne]:
    """Les textes à saisir dans `champs`, l'inventaire une fois les fichiers joints : ni là où
    l'utilisateur avait saisi avant l'ordre, ni là où il a tapé depuis. Un champ rempli sans clé
    sûre (ni id ni name) n'est jamais écrasé, faute de savoir qui l'a rempli."""
    saisis = {c.cle for c in avant if c.rempli}
    return adaptateur.consignes(
        [c for c in champs if c.cle not in saisis and not c.touche and (c.nomme or not c.rempli)],
        valeurs,
    )


def bilan_final(
    avant: list[ChampDuFormulaire],
    apres: list[ChampDuFormulaire],
    *,
    consignes: list[Consigne],
    fichiers: Sequence[FichierPrevu],
) -> list[ChampPreRempli]:
    """Le `bilan` de l'inventaire final `apres` : ce que l'utilisateur a tapé pendant le
    pré-remplissage compte comme déjà saisi."""
    saisis = [*avant, *(c for c in apres if c.touche)]
    return bilan(apres, deja_saisis=saisis, consignes=consignes, fichiers=fichiers)
