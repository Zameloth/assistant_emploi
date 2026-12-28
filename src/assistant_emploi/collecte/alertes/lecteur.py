"""L'interface d'un lecteur d'alertes : ce qu'il reçoit (le message stocké) et ce qu'il rend
(les Offres vues, et le nombre de cartes ignorées). Un lecteur est une fonction pure, sans base ni
réseau : chaque Source (LinkedIn, Indeed, France Travail…) a le sien, choisi par
l'expéditeur exact du message.

La lecture l'appelle hors de toute transaction (`lecture._lire_un_message`). C'est là, entre le
lecteur et l'enregistrement des Offres, que la lecture résout les liens de suivi (`lien_de_suivi`
d'une Offre vue, HelloWork, WTTJ, Thales, TotalEnergies : réseau, requêtes espacées, voir
`liens.LiensDeSuivi`), jamais dans le lecteur lui-même."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from assistant_emploi.collecte.vocabulaire import INCONNUS, ChampsCollectes, Mention


@dataclass(frozen=True)
class MessageAlerte:
    """Le message stocké par la Relève, tel qu'un lecteur le lit."""

    expediteur: str
    objet: str
    recu_le: datetime
    """La date du message (avec son fuseau) : la date de l'Apparition, et la référence d'une
    ancienneté relative (« il y a 3 jours »)."""
    corps: str | None
    corps_html: str | None


@dataclass(frozen=True)
class OffreVue:
    """Une Offre telle que l'email d'alerte la montre ; elle passera par `enregistrer_offre`."""

    titre: str
    entreprise: str
    lieu: str = ""
    """Le lieu tel que l'email l'écrit (« Paris », « Lyon 3e - 69 »), sans le mode de travail."""
    url: str | None = None
    """L'URL de l'Offre, sans paramètre de suivi : elle porte l'ID de la Source (clé de
    déduplication, voir `analyser_url`)."""
    lien_de_suivi: str | None = None
    """Le lien de suivi de l'email (HelloWork, WTTJ, Thales, TotalEnergies), quand l'email ne donne
    pas l'URL de l'Offre : la lecture le résout en `url` par `LiensDeSuivi`, hors du lecteur."""
    collectes: ChampsCollectes = INCONNUS
    """Le contrat et le télétravail quand l'email les donne."""
    texte: str | None = None
    """Le texte de l'Offre quand l'email en donne un : un extrait de description, ou, quand
    l'email porte l'annonce entière, son texte complet, que l'Adéquation lit comme celui d'un ATS
    (`OffreCanonique.texte_retenu`)."""
    texte_partiel: bool = False
    """Vrai quand `texte` n'est qu'un extrait ou une description dont on n'a pas démontré qu'elle
    est complète (France Travail, Crédit Agricole) : il va sur l'Apparition, et l'Adéquation lui
    préfère tout texte complet, même plus court (`OffreCanonique.texte_retenu`)."""
    mentions: tuple[Mention, ...] = ()
    publiee_le: date | None = None
    """La date de publication que la Source annonce ; elle va sur l'Apparition. Quand l'email ne
    donne qu'une ancienneté (Indeed : « il y a 3 jours »), c'est une approximation : le jour du
    message (à Paris) moins l'ancienneté."""

    salaire_affiche: str | None = None
    """Le salaire tel que l'email l'affiche (« 45 000 - 55 000 € / an »), gardé sur l'Apparition."""


@dataclass(frozen=True)
class CartesLues:
    """Ce qu'un lecteur rend d'un email qu'il comprend."""

    offres: list[OffreVue]
    ignorees: int = 0
    """Les cartes d'Offre reconnues mais ignorées, faute de titre ou de référence : l'email est lu
    quand même, et `/metrics` expose leur nombre."""


class AucuneOffre(ValueError):
    """Le lecteur ne reconnaît aucune carte d'Offre dans l'email : son gabarit a sans doute
    changé. Un email reconnu qui ne montre aucune Offre à lire (que des annonces sponsorisées)
    n'est pas cette erreur : le lecteur ne rend alors aucune Offre."""


LireAlerte = Callable[[MessageAlerte], CartesLues]
"""Un lecteur : il lève une exception (`AucuneOffre` si aucune carte) sur un email qu'il ne
comprend pas, et ne rend aucune Offre pour un email qu'il comprend mais qui n'a rien à lire."""
