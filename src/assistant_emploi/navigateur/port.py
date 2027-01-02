"""Le port du navigateur supervisé : ce que le `pilote` lui demande par le CDP. `PageLue` et
`CadreEnregistre` sont aussi ce que l'extension envoie à l'app (#126)."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from assistant_emploi.navigateur.pre_remplissage import PreRemplissage, ValeursDuDossier


class CdpIndisponible(RuntimeError):
    """Le navigateur est injoignable, ou refuse la commande."""


class AucunePageOuverte(LookupError):
    """Aucun onglet du navigateur supervisé n'affiche une page web (`http` ou `https`)."""


class OngletFerme(LookupError):
    """L'onglet demandé n'est plus ouvert dans le navigateur supervisé (fermé par l'utilisateur, ou
    Chromium relancé)."""


class ChampLu(BaseModel):
    """Un champ à saisir d'un formulaire, tel que le DOM le donne (#65) : une zone de texte, un
    champ texte d'une ligne, un éditeur de texte riche, ou un choix (liste, groupe de boutons ou
    de cases, #119), visible. Ni les cases isolées, ni les fichiers, ni les champs typés (email,
    téléphone, date…)."""

    model_config = ConfigDict(frozen=True)

    balise: Literal["textarea", "input", "editable", "choix"]
    libelle: str
    """Le texte qui nomme le champ (`aria-labelledby`, `<label>`, `aria-label`, ou le texte qui
    le précède au plus près), espaces normalisés ; vide si rien ne le nomme."""
    libelle_explicite: bool = True
    """Faux quand le libellé est seulement le texte qui précède le champ (ou son `title`) : ce
    peut être un titre de section ou la description de l'Offre."""
    nom: str | None = None
    identifiant: str | None = None
    autocomplete: str | None = None
    indication: str | None = None
    """Le texte indicatif du champ vide (`placeholder`)."""
    aide: str | None = None
    """Le texte d'aide du champ (`aria-describedby`, ou le reste du texte de son conteneur)."""
    limite: int | None = None
    """`maxlength`, quand le champ en a un."""
    options: list[str] | None = None
    """Les options d'un choix, dans l'ordre de la page ; `None` pour un menu maison fermé (les lire
    demanderait un clic), et pour un champ à saisir."""
    multiple: bool = False
    """Un choix où plusieurs options peuvent être cochées."""
    obligatoire: bool = False
    document: str
    """L'URL du document (la page ou l'une de ses iframes) où se trouve le champ."""


class PageLue(BaseModel):
    """Ce que « Lire cette page » a lu d'un onglet."""

    model_config = ConfigDict(frozen=True)

    url: str
    titre: str
    champs: list[ChampLu]


class CadreEnregistre(BaseModel):
    """Le DOM sérialisé d'un cadre d'un onglet, pour « Enregistrer cette page »."""

    model_config = ConfigDict(frozen=True)

    url: str
    html: str


class Cdp(Protocol):
    async def creer_onglet(self, url: str) -> str:
        """Ouvre `url` dans un nouvel onglet (`Target.createTarget`) ; renvoie son `targetId`.
        Lève `CdpIndisponible`."""
        ...

    async def lire_page(self, onglet: str | None = None) -> PageLue:
        """Lit les champs à saisir de l'onglet `onglet` (un `targetId`, même s'il n'est pas
        affiché), ou à défaut de l'onglet actif, et de ses iframes : sans clic, sans saisie,
        sans navigation ni requête de la page. Lève `CdpIndisponible`, `AucunePageOuverte` (aussi
        quand `onglet` est ouvert sur une page qui n'est pas web : aucun autre onglet n'est lu à
        sa place), et `OngletFerme` si `onglet` n'est plus ouvert."""
        ...

    async def pre_remplir(self, onglet: str | None, valeurs: ValeursDuDossier) -> PreRemplissage:
        """Remplit le formulaire de l'onglet `onglet` (ou à défaut de l'onglet actif) avec
        `valeurs`, par l'adaptateur de l'ATS reconnu à l'URL de la page ou de l'une de ses
        iframes, sans jamais soumettre, changer d'étape ni quitter la page, ni écraser un champ
        déjà saisi ; l'état de chaque champ est montré dans la page. Lève `CdpIndisponible`,
        `AucunePageOuverte`, `OngletFerme`, `PreRemplissageRefuse` (LinkedIn, Indeed,
        HelloWork) et `AtsInconnu`."""
        ...

    async def activer_onglet(self, onglet: str) -> bool:
        """Affiche l'onglet `onglet` (`Target.activateTarget`), sans rien faire à sa page ; faux
        s'il n'est plus ouvert. Lève `CdpIndisponible`."""
        ...

    async def fermer_onglet(self, onglet: str) -> None:
        """Ferme l'onglet `onglet` (`Target.closeTarget`) ; un onglet déjà fermé n'est pas une
        erreur. Lève `CdpIndisponible`."""
        ...

    async def joignable(self) -> bool:
        """Le CDP répond-il ? Faux, sans exception, si le navigateur est injoignable."""
        ...
