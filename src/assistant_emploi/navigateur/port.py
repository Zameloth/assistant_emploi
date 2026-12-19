"""Le port du navigateur supervisé : ce que le `pilote` lui demande par le CDP."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict


class CdpIndisponible(RuntimeError):
    """Le navigateur est injoignable, ou refuse la commande."""


class AucunePageOuverte(LookupError):
    """Aucun onglet du navigateur supervisé n'affiche une page web (`http` ou `https`)."""


class ChampLu(BaseModel):
    """Un champ à saisir d'un formulaire, tel que le DOM le donne (#65) : une zone de texte, un
    champ texte d'une ligne ou un éditeur de texte riche, visible. Ni les choix (listes, cases),
    ni les fichiers, ni les champs typés (email, téléphone, date…)."""

    model_config = ConfigDict(frozen=True)

    balise: Literal["textarea", "input", "editable"]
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
    obligatoire: bool = False
    document: str
    """L'URL du document (la page ou l'une de ses iframes) où se trouve le champ."""


class PageLue(BaseModel):
    """Ce que « Lire cette page » a lu de l'onglet actif."""

    model_config = ConfigDict(frozen=True)

    url: str
    titre: str
    champs: list[ChampLu]


class Cdp(Protocol):
    async def creer_onglet(self, url: str) -> str:
        """Ouvre `url` dans un nouvel onglet (`Target.createTarget`) ; renvoie son `targetId`.
        Lève `CdpIndisponible`."""
        ...

    async def lire_page(self) -> PageLue:
        """Lit les champs à saisir de l'onglet actif et de ses iframes, sans clic, sans saisie,
        sans navigation ni requête de la page. Lève `CdpIndisponible`, `AucunePageOuverte`."""
        ...

    async def joignable(self) -> bool:
        """Le CDP répond-il ? Faux, sans exception, si le navigateur est injoignable."""
        ...
