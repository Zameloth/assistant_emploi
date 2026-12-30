from dataclasses import dataclass
from datetime import date, datetime

from pydantic import HttpUrl, TypeAdapter, ValidationError
from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from assistant_emploi.collecte.url import analyser_url_ou_rien
from assistant_emploi.collecte.vocabulaire import (
    SOURCE_MANUELLE,
    SOURCES_GENERALISTES,
    ChampsCollectes,
    Contrat,
    Mention,
    Teletravail,
)
from assistant_emploi.db import Base

SOURCES_A_DATE_APPROXIMATIVE = frozenset({"indeed"})
"""Les Sources dont la date de publication est déduite d'une ancienneté (« il y a 3 jours »),
donc approximative."""


@dataclass(frozen=True)
class TexteOffre:
    """Le texte retenu d'une Offre, et s'il n'est qu'un extrait d'alerte : on ne lit jamais l'un
    sans l'autre."""

    contenu: str
    partiel: bool = False


@dataclass(frozen=True)
class LienDeCandidature:
    """Où l'on candidate à une Offre : l'URL et la Source d'une même Apparition."""

    url: str | None
    """`None` si aucune Apparition n'a d'URL valide."""
    source: str


_URL_HTTP = TypeAdapter(HttpUrl)


class OffreCanonique(Base):
    """Une Offre, une seule fois, quel que soit le nombre de Sources qui la montrent."""

    __tablename__ = "offre_canonique"

    id: Mapped[int] = mapped_column(primary_key=True)
    entreprise: Mapped[str] = mapped_column(String)
    titre: Mapped[str] = mapped_column(String)
    ville: Mapped[str] = mapped_column(String, default="")
    # Champs de l'Offre trouvés à la collecte (ATS, JSON-LD, modèle) ; `None` veut dire « inconnu »,
    # et un champ inconnu n'écarte jamais l'Offre. Une valeur connue n'est jamais écrasée.
    contrat: Mapped[Contrat | None] = mapped_column(String)
    teletravail: Mapped[Teletravail | None] = mapped_column(String)
    # `ats:slug:id`, quand l'Offre a été vue sur un ATS supporté.
    cle_ats: Mapped[str | None] = mapped_column(String, unique=True)
    ecartee_du_pre_tri: Mapped[str | None] = mapped_column(String)
    """Pourquoi le polling ne l'a pas envoyée au Pré-tri (hors France, trop ancienne au premier
    passage…) ; `None` pour toute autre Offre."""
    creee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    derniere_vue_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attendue_depuis: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Le départ du SLO de fraîcheur : le polling qui l'a trouvée, ou la première Relève prévue
    après la réception de son email d'alerte. Vide si elle n'est pas partie en Adéquation par là
    (ajoutée à la main, écartée du Pré-tri)."""
    ouverte_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'utilisateur a ouvert sa page depuis l'app pour la dernière fois (#152) : la plus
    récente est l'Offre à laquelle le panneau propose de rattacher une page inconnue."""
    lectures_sans_offre: Mapped[int | None] = mapped_column(Integer)
    """Les lectures réussies de suite du board d'où l'Offre manquait ; vide tant que le board ne
    l'a jamais listée (une Offre collée à la main, hors du filtre de l'API : jamais disparue) ;
    remis à zéro quand elle y figure."""
    disparue_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'Offre a été déclarée disparue de sa Source ; vide si elle y figure (réversible)."""
    disparue_de: Mapped[str | None] = mapped_column(String)
    """Le board d'où elle a disparu (`<ats>:<slug>`) ; vide si elle n'est pas disparue."""

    apparitions: Mapped[list["Apparition"]] = relationship(
        back_populates="offre", order_by="Apparition.id"
    )

    @property
    def champs(self) -> ChampsCollectes:
        return ChampsCollectes(self.contrat, self.teletravail)

    def completer_champs(self, trouves: ChampsCollectes) -> None:
        """Comble le contrat et le télétravail inconnus ; une valeur connue reste."""
        complets = self.champs.completer(trouves)
        self.contrat, self.teletravail = complets.contrat, complets.teletravail

    @property
    def publiee_le(self) -> date | None:
        """La date de publication de l'Offre : la plus ancienne que ses Apparitions annoncent ;
        `None` si aucune Source n'en donne."""
        return min((a.publiee_le for a in self.apparitions if a.publiee_le), default=None)

    @property
    def publiee_le_approximative(self) -> bool:
        """Vrai quand seules des Sources à date approximative (Indeed) annoncent `publiee_le` :
        une Source exacte qui donne le même jour l'emporte. Faux sans date."""
        publiee_le = self.publiee_le
        return publiee_le is not None and all(
            a.source in SOURCES_A_DATE_APPROXIMATIVE
            for a in self.apparitions
            if a.publiee_le == publiee_le
        )

    @property
    def urls(self) -> list[str]:
        """Les URL de ses Apparitions, de la plus ancienne à la plus récente."""
        return [a.url for a in self.apparitions if a.url]

    @property
    def premiere_url(self) -> str | None:
        return next(iter(self.urls), None)

    @property
    def lien_de_candidature(self) -> LienDeCandidature:
        """Le lien et la Source de la Candidature et du Tri, pris à une seule Apparition : celle
        dont l'URL révèle un ATS, sinon celle du site ou de l'alerte carrière de l'entreprise,
        sinon toute autre qui a une URL (Source généraliste, ou saisie à la main) ; à rang égal,
        la plus ancienne. Une URL mal formée ne compte pas. Sans URL, la Source est celle de la
        première Apparition."""
        # `min` garde la première à rang égal, et les Apparitions sont dans l'ordre d'arrivée.
        retenue = min(
            (a for a in self.apparitions if a.adresse),
            key=lambda a: a.rang_de_candidature,
            default=None,
        )
        if retenue is not None:
            return LienDeCandidature(retenue.adresse, retenue.source)
        return LienDeCandidature(
            None, self.apparitions[0].source if self.apparitions else SOURCE_MANUELLE
        )

    @property
    def texte_de_l_offre(self) -> "TexteOffre | None":
        """Le texte que lisent l'Adéquation, le Tri et les Labels, et s'il est partiel : le plus
        long des textes complets des Apparitions ; à défaut seulement, le plus long des textes
        partiels (un texte complet l'emporte sur tout extrait, même plus court ; un texte blanc ne
        compte pas). `None` sans texte."""
        avec_texte = [a for a in self.apparitions if a.texte and a.texte.strip()]
        retenue = max(
            avec_texte, key=lambda a: (not a.texte_partiel, len(a.texte or "")), default=None
        )
        return TexteOffre(retenue.texte or "", retenue.texte_partiel) if retenue else None

    @property
    def texte_retenu(self) -> str | None:
        """Le texte de `texte_de_l_offre`, sans son caractère partiel."""
        texte = self.texte_de_l_offre
        return texte.contenu if texte else None

    @property
    def texte_retenu_partiel(self) -> bool:
        """Vrai si le texte retenu n'est qu'un extrait d'alerte (aucune Apparition n'a de texte
        complet) ; faux sans texte."""
        texte = self.texte_de_l_offre
        return texte.partiel if texte else False


class Apparition(Base):
    """La présence d'une Offre canonique sur une Source donnée."""

    __tablename__ = "apparition"
    __table_args__ = (
        Index("ix_apparition_cle_source", "cle_source"),
        Index("ix_apparition_url_normalisee", "url_normalisee"),
        Index("ix_apparition_offre_id", "offre_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"))
    source: Mapped[str] = mapped_column(String)
    # `linkedin:<id>`, `indeed:<jk>`… quand la Source fournit un ID.
    cle_source: Mapped[str | None] = mapped_column(String)
    url: Mapped[str | None] = mapped_column(Text)
    # URL sans fragment ni paramètres de suivi, pour reconnaître une URL déjà vue.
    url_normalisee: Mapped[str | None] = mapped_column(String)
    texte: Mapped[str | None] = mapped_column(Text)
    texte_partiel: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    """Vrai quand `texte` n'est qu'un extrait d'alerte (France Travail) ou une description dont la
    complétude n'est pas démontrée (Crédit Agricole) ; faux pour un texte d'ATS ou de page. Un
    texte partiel ne vient qu'après tout texte complet (`OffreCanonique.texte_retenu`)."""
    vue_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    publiee_le: Mapped[date | None] = mapped_column(Date)
    """La date de publication que la Source annonce : l'ATS pour le polling (sa première
    publication, jamais une mise à jour) ; pour une alerte, seulement celle qui donne une
    ancienneté (Indeed : approximation, le jour de l'email à Paris moins l'ancienneté, LinkedIn la
    laisse vide). Vide quand la Source n'en donne pas."""
    message_releve_id: Mapped[int | None] = mapped_column(ForeignKey("message_releve.id"))
    """L'email d'alerte qui l'a montrée ; vide hors des alertes."""
    mentions: Mapped[list[Mention]] = mapped_column(JSON, default=list, server_default="[]")
    """Ce que l'email d'alerte disait de l'Offre (`Mention` : « Recrutement actif »,
    « Candidature simplifiée ») ; vide hors des alertes."""
    salaire_affiche: Mapped[str | None] = mapped_column(String)
    """Le salaire tel que l'email d'alerte l'affichait (« 45 000 - 55 000 € / an », HelloWork),
    sans interprétation : ce ne sont pas les Prétentions. Vide s'il n'en affichait pas, et hors
    des alertes."""

    lecture_texte_echouee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand LinkedIn a refusé la lecture de la page de l'Offre (#105) : l'Offre n'est plus
    lue, ni reprise par le rattrapage, pour ne pas repayer une Adéquation à chaque essai."""

    texte_lu_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand le texte de la page a été posé, lue par le worker (LinkedIn, #105) ou par l'extension
    (#128) : si l'Adéquation terminée de l'Offre
    commence avant, elle a été faite sans lui, et le rattrapage la remet en file. Vide si
    l'extension a lu une Offre à ne pas réévaluer."""

    offre: Mapped[OffreCanonique] = relationship(back_populates="apparitions")

    @property
    def adresse(self) -> str | None:
        """L'URL telle qu'on l'ouvre et que `suivi.yaml` l'accepte, en https si elle a été collée
        sans schéma (`jobs.lever.co/…`) ; `None` sans URL ou si elle est mal formée."""
        url = (self.url or "").strip()
        if not url:
            return None
        if "//" not in url.split("?")[0]:
            url = f"https://{url}"
        try:
            _URL_HTTP.validate_python(url)
        except ValidationError:
            return None
        return url

    @property
    def rang_de_candidature(self) -> int:
        """L'ordre de préférence pour candidater (`OffreCanonique.lien_de_candidature`) : un ATS,
        puis le site de l'entreprise, puis le reste."""
        reference = analyser_url_ou_rien(self.adresse) if self.adresse else None
        if reference is not None and reference.cle_ats:
            return 0
        return 2 if self.source in (*SOURCES_GENERALISTES, SOURCE_MANUELLE) else 1


class AliasEntrepriseCible(Base):
    """Un alias d'Entreprise cible, copié de `entreprises_cibles.yaml` à chaque polling (qui relit
    le fichier) : la déduplication des alertes, qui n'a pas le Dépôt, le lit ici."""

    __tablename__ = "alias_entreprise_cible"

    alias: Mapped[str] = mapped_column(String, primary_key=True)
    nom: Mapped[str] = mapped_column(String, primary_key=True)
    """Le `nom` de l'Entreprise cible."""


class EtatEntrepriseCible(Base):
    """L'état technique du polling d'une Entreprise cible à accès ATS. L'Entreprise cible
    elle-même est dans `entreprises_cibles.yaml` (Dépôt emploi) : cette ligne ne la définit pas."""

    __tablename__ = "etat_entreprise_cible"

    cle: Mapped[str] = mapped_column(String, primary_key=True)
    """`<ats>:<slug>`, le slug en minuscules."""
    nom: Mapped[str] = mapped_column(String)
    ats: Mapped[str] = mapped_column(String(32))
    slug: Mapped[str] = mapped_column(String)
    suivie_depuis: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """Le premier polling de son board (ou son ajout automatique)."""
    dernier_polling_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erreur: Mapped[str | None] = mapped_column(Text)
    """L'erreur du dernier polling ; vide s'il a réussi."""
    hote_bloquant: Mapped[str | None] = mapped_column(String)
    """L'hôte de site carrière dont le blocage a empêché la lecture ; vide depuis la dernière
    lecture réussie. S'il est en pause, l'Entreprise cible jamais lue n'est pas une panne."""
    cassee: Mapped[bool] = mapped_column(Boolean, default=False)
    """Le board répond 404 : le slug n'existe plus chez l'ATS (alimente une métrique d'alerte)."""
    etag: Mapped[str | None] = mapped_column(String)
    """L'ETag du board au dernier polling réussi, pour une requête conditionnelle."""
    board_vide_depuis: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Depuis quand le board ne publie aucune Offre ; vide s'il en publie."""
    ajoutee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'assistant l'a ajoutée de lui-même à `entreprises_cibles.yaml` ; le Digest suivant
    l'annonce."""
    retiree_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'utilisateur l'a retirée d'un geste : l'ajout automatique ne la remet plus."""
    presente: Mapped[bool] = mapped_column(Boolean, default=False)
    """Dans `entreprises_cibles.yaml` au dernier polling (ou depuis son ajout automatique) ; seules
    les entreprises présentes comptent dans les métriques, et la fiche de l'Offre."""
    annoncee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand le Digest a annoncé son ajout automatique."""
    premiere_lecture_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """La première lecture réussie du board : avant elle, seules les Offres récentes partent en
    Adéquation."""


class LienDeSuiviResolu(Base):
    """Le cache des liens de suivi des emails d'alerte : un lien n'est résolu qu'une fois, même
    d'une lecture à l'autre. Seule son empreinte est gardée : le lien porte des identifiants de
    suivi qui n'ont rien à faire en base."""

    __tablename__ = "lien_de_suivi_resolu"

    empreinte: Mapped[str] = mapped_column(String(64), primary_key=True)
    """Le SHA-256 du lien, en hexadécimal."""
    url: Mapped[str | None] = mapped_column(Text)
    """L'URL de l'Offre où il mène ; vide si le lien ne mène à aucune Offre reconnue (expiré)."""
    resolu_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """Quand le lien a été résolu, ou reconnu comme ne menant à aucune Offre."""


class BlocageHote(Base):
    """Un hôte de site carrière qui a répondu 403, 429 ou par un challenge : plus aucun appel ne
    lui est fait (polling ni enrichissement par lien) tant que l'utilisateur ne l'a pas débloqué.
    Compté par une métrique d'alerte de l'exploitation."""

    __tablename__ = "hote_bloque"

    hote: Mapped[str] = mapped_column(String, primary_key=True)
    """Le nom d'hôte, en minuscules (`<tenant>.wd3.myworkdayjobs.com`)."""
    motif: Mapped[str] = mapped_column(Text)
    """Le statut ou le challenge, et le chemin qui l'a reçu."""
    bloque_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    en_pause_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'utilisateur a accepté ce blocage, pour une durée indéterminée : il n'alerte plus,
    mais l'hôte reste bloqué. Le déblocage y met fin, la ligne disparaît."""
    motif_pause: Mapped[str | None] = mapped_column(Text)
