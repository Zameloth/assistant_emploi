import datetime as dt
import logging
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, IPvAnyNetwork, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

logger = logging.getLogger(__name__)

# `SOURCES_IDENTITE=*` : toute source, IPv4 et IPv6.
TOUTE_SOURCE = ["0.0.0.0/0", "::/0"]

# L'origine d'une extension : un UUID tiré par Firefox, l'identifiant de l'extension sous Chrome.
ORIGINE_EXTENSION = re.compile(
    r"moz-extension://[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|chrome-extension://[a-p]{32}"
)


def chemin_dist_par_defaut() -> Path:
    """Build de la SPA : `frontend/dist` du dépôt en développement, `/app/frontend/dist` dans
    l'image (le package y est installé hors du dépôt, ADR 0002)."""
    racine = Path(__file__).resolve().parents[2]
    if (racine / "frontend").is_dir():
        return racine / "frontend" / "dist"
    return Path("/app/frontend/dist")


Effort = Literal["low", "medium", "high"]
"""Effort de raisonnement demandé au modèle d'un étage (réglage `LLM_EFFORT_*`)."""


class Settings(BaseSettings):
    """Configuration lue dans l'environnement (voir `.env.example`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Délai sans heartbeat au-delà duquel un worker est considéré mort et ses travaux repris.
    # Large : du code synchrone peut bloquer la boucle asyncio d'un worker bien vivant.
    delai_worker_mort: float = 300.0

    database_url: str = "postgresql+psycopg://assistant:assistant@localhost:5432/assistant_emploi"

    # Heure (Paris) du Digest quotidien : hors de la fenêtre de sauvegarde (3 h 45 à 4 h 15), sinon
    # le worker refuse de démarrer.
    digest_heure: dt.time = dt.time(8, 0)

    # Fenêtre glissante de la déduplication floue, depuis la dernière vue de l'Offre.
    fenetre_deduplication_jours: int = Field(default=30, ge=30, le=45)

    # Lectures réussies et non vides de suite sans l'Offre avant de la déclarer disparue.
    lectures_avant_disparition: int = Field(default=3, ge=1)

    # Authentification (ADR 0003). `tailscale` par défaut : sans configuration, tout est refusé.
    auth_mode: Literal["tailscale", "dev", "demo"] = "tailscale"
    tailscale_login: str | None = None
    # Origine publique vue par le navigateur (ex. `https://aspire.example.ts.net:8444`), pour le
    # contrôle CSRF de `Origin` derrière `tailscale serve` (uvicorn y voit `http`).
    public_origin: str | None = None
    # Origines exactes de l'extension navigateur (séparées par des virgules, une par navigateur),
    # acceptées en plus de celle de l'app. Vide : aucune extension. Illisible : démarrage refusé.
    origines_extension: Annotated[list[str], NoDecode] = []
    # IP ou réseaux (séparés par des virgules) d'où l'en-tête d'identité est cru : sur aspire, la
    # passerelle du réseau du Projet, par où arrive le port publié que sert `tailscale serve`
    # (fixée dans compose.aspire.yml). `*` : toute source (essais locaux). Vide en mode
    # `tailscale` : démarrage refusé (échec fermé, ADR 0003).
    sources_identite: Annotated[list[IPvAnyNetwork], NoDecode] = []

    # Adresse du CDP de neko, jointe par le `pilote` (jamais publiée) : `pilote` partage le
    # réseau de neko, donc l'hôte est local. Le port est celui de `--remote-debugging-port`.
    cdp_hote: str = "127.0.0.1"
    cdp_port: int = 9222
    # Le dossier privé où « Enregistrer cette page » range ses instantanés du DOM (#95) : le
    # volume `instantanes` du `pilote`, hors du dépôt public.
    instantanes_dir: Path = Path("/instantanes")
    # Adresse de l'interface de neko vue par le navigateur de l'utilisateur (ex.
    # `https://aspire.example.ts.net:8445`, servie par `tailscale serve`) : l'écran partagé du
    # formulaire l'ouvre dans une iframe (#65). Vide : pas d'écran partagé.
    neko_url: str | None = None

    # Build de la SPA, servi par web. Absolu : le répertoire courant varie.
    frontend_dist: Path = Field(default_factory=chemin_dist_par_defaut)

    # Socle LLM. `cassette` par défaut : sans configuration, aucun appel payant n'est possible.
    llm_mode: Literal["reel", "cassette", "enregistrement"] = "cassette"
    # Absolu : le package est installé hors du dépôt dans l'image, le répertoire courant varie.
    llm_cassettes: Path | None = None
    llm_modele_triage: str = "anthropic/claude-haiku-5.5"
    llm_modele_redaction: str = "anthropic/claude-sonnet-5.5"
    # Effort de raisonnement par étage, transmis à OpenRouter : le raisonnement est facturé
    # comme de la sortie. Toujours explicite : `high` équivaut au défaut de Sonnet 5.5, `medium`
    # à celui de Haiku 5.5. Un modèle sans raisonnement ignore l'effort, que le journal note
    # quand même.
    llm_effort_triage: Effort = "low"
    llm_effort_redaction: Effort = "low"
    # Effort propre à l'Adéquation complète, quel que soit son étage : à l'étage `triage`, le
    # Pré-tri (Haiku) garde `LLM_EFFORT_TRIAGE` et l'Adéquation complète prend celui-ci. Vide :
    # l'effort de l'étage de l'Adéquation complète.
    llm_effort_adequation: Effort | None = None
    openrouter_api_key: SecretStr | None = None
    # Étage de l'Adéquation complète ; le Pré-tri est toujours à l'étage `triage`.
    llm_etage_adequation: Literal["triage", "redaction"] = "redaction"
    # Routage OpenRouter par étage (`provider.order`, JSON : `["anthropic"]`), pour relire le
    # cache chez le même fournisseur. Vide : le fournisseur d'origine du modèle.
    llm_fournisseurs_triage: list[str] | None = None
    llm_fournisseurs_redaction: list[str] | None = None
    # Autorise les autres fournisseurs quand ceux de la liste sont indisponibles.
    llm_fournisseurs_repli: bool = True

    # Service Dépôt (ADR 0001). Le clone vit sur un volume ; vide, il est cloné au démarrage
    # depuis `depot_distant` avec la deploy key (clé privée SSH encodée en base64).
    depot_clone: Path = Path("/depot")
    depot_distant: str | None = None
    depot_deploy_key: SecretStr | None = None
    # Ligne known_hosts de l'hôte git, exigée en SSH : l'hôte est vérifié strictement.
    depot_known_hosts: str | None = None
    depot_intervalle_pull: float = 300.0
    # Délais : une commande git (un fetch bloqué ne garde pas le verrou), la connexion SSH.
    depot_timeout_git: float = Field(default=120.0, gt=0)
    depot_timeout_connexion_ssh: int = Field(default=15, gt=0)
    # Compilation LaTeX par le service Dépôt : répertoires ajoutés à TEXINPUTS (JSON, par
    # exemple `["/depot/cv"]` si `altacv.cls` n'est pas dans TeX Live) et délai en secondes.
    depot_chemins_tex: list[Path] = []
    depot_delai_compilation: float = Field(default=180.0, gt=0)
    # L'API interne du service Dépôt, pour web et worker.
    depot_api_url: str = "http://depot:8000"
    depot_timeout_api: float = Field(default=30.0, gt=0)

    # Relève IMAP via Proton Bridge. Les identifiants sont ceux que `info` affiche dans Bridge
    # (après `docker compose run --rm bridge init`), pas ceux du compte Proton. Vides, la Relève
    # échoue proprement et son heartbeat vieillit.
    bridge_hote: str = "bridge"
    bridge_port_imap: int = Field(default=143, gt=0)
    bridge_utilisateur: str | None = None
    bridge_mot_de_passe: SecretStr | None = None
    # Expéditeurs connus sans intérêt, écartés avant tout LLM (adresse, domaine ou `*.domaine`,
    # séparés par des virgules), en plus des pubs Proton.
    messagerie_expediteurs_ecartes: Annotated[list[str], NoDecode] = []

    # Texte des Offres d'alerte LinkedIn (#105) : lecture de leur page publique, sans compte.
    # Faux : aucune requête LinkedIn, l'Adéquation se fait sur le résumé et le rattrapage refuse.
    linkedin_lecture: bool = True
    # Secondes minimales entre deux requêtes LinkedIn : la sobriété qui évite un 429.
    linkedin_delai_lectures: float = Field(default=30.0, ge=0)
    # Cron (Europe/Paris) du rattrapage nocturne du texte des Offres LinkedIn (#106) ; refusé
    # dans la fenêtre de la sauvegarde (3 h 45 à 4 h 15), le worker ne démarre pas.
    linkedin_rattrapage_cron: str = "15 2 * * *"
    # Offres lues au plus par passage : le worker n'a qu'une concurrence de 1, chaque lecture
    # attend `linkedin_delai_lectures` ; les suivantes sont reprises la nuit suivante.
    linkedin_rattrapage_plafond: int = Field(default=30, ge=1)

    # Réévaluation des Offres jugées sur un extrait d'alerte, ou sans texte, dont le texte complet
    # est arrivé depuis (#112, #151) : cron (Europe/Paris, refusé dans la fenêtre de la
    # sauvegarde), et Offres mises en file au plus par passage, chacune une Adéquation payée
    # (Pré-tri et complète).
    reevaluation_extraits_cron: str = "30 4 * * *"
    reevaluation_extraits_plafond: int = Field(default=20, ge=1)

    # Traces OTel vers Langfuse : exportées seulement si les trois sont renseignés.
    # `LANGFUSE_BASE_URL` est le nom actuel des SDK Langfuse ; `LANGFUSE_HOST`, l'ancien.
    langfuse_host: str | None = Field(
        default=None, validation_alias=AliasChoices("langfuse_base_url", "langfuse_host")
    )
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

    # Web Push (VAPID). Générer la paire : `uv run python -m assistant_emploi.notifications.vapid`.
    # La clé privée est un secret ; vides, les routes de push répondent 503.
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    # Contact du serveur exigé par les services de push (`mailto:` ou `https:`).
    vapid_sujet: str | None = None

    # Hôtes (séparés par des virgules, `*.` accepté) des services de push que l'on accepte comme
    # endpoint d'abonnement : l'endpoint vient du client, le serveur le contacte (SSRF).
    push_hotes_autorises: str = (
        "fcm.googleapis.com,*.push.apple.com,updates.push.services.mozilla.com,*.notify.windows.com"
    )

    @property
    def effort_adequation(self) -> Effort:
        """L'effort de l'Adéquation complète : le sien (`LLM_EFFORT_ADEQUATION`) l'emporte, sinon
        celui de son étage. Une seule règle, pour le pipeline, la campagne et ses marqueurs."""
        if self.llm_effort_adequation is not None:
            return self.llm_effort_adequation
        if self.llm_etage_adequation == "triage":
            return self.llm_effort_triage
        return self.llm_effort_redaction

    @field_validator("auth_mode", mode="before")
    @classmethod
    def _auth_mode_errone_donne_strict(cls, valeur: object) -> object:
        """ADR 0003 : toute config absente ou erronée donne le mode strict."""
        if valeur in ("tailscale", "dev", "demo"):
            return valeur
        if valeur in ("", None):
            return "tailscale"
        logger.error("AUTH_MODE=%r inconnu : repli sur le mode strict `tailscale`", valeur)
        return "tailscale"

    @field_validator(
        "public_origin",
        "vapid_public_key",
        "vapid_private_key",
        "vapid_sujet",
        "llm_effort_adequation",
        mode="before",
    )
    @classmethod
    def _vide_donne_none(cls, valeur: object) -> object:
        return None if valeur == "" else valeur

    @field_validator("llm_fournisseurs_triage", "llm_fournisseurs_redaction", mode="before")
    @classmethod
    def _fournisseurs_vides(cls, valeur: object) -> object:
        return None if valeur in ("", []) else valeur

    @field_validator("bridge_utilisateur", "bridge_mot_de_passe", mode="before")
    @classmethod
    def _identifiants_vides(cls, valeur: object) -> object:
        return None if valeur == "" else valeur

    @field_validator("sources_identite", mode="before")
    @classmethod
    def _sources_en_liste(cls, valeur: object) -> object:
        if isinstance(valeur, str):
            entrees = [e.strip() for e in valeur.split(",") if e.strip()]
            return [r for e in entrees for r in (TOUTE_SOURCE if e == "*" else [e])]
        return valeur

    @field_validator("messagerie_expediteurs_ecartes", "origines_extension", mode="before")
    @classmethod
    def _virgules_en_liste(cls, valeur: object) -> object:
        if isinstance(valeur, str):
            return [e.strip() for e in valeur.split(",") if e.strip()]
        return valeur

    @field_validator("origines_extension")
    @classmethod
    def _origines_d_extension_exactes(cls, valeur: list[str]) -> list[str]:
        for origine in valeur:
            if not ORIGINE_EXTENSION.fullmatch(origine):
                raise ValueError(f"{origine!r} n'est pas l'origine complète d'une extension")
        return valeur

    @field_validator("llm_cassettes", mode="before")
    @classmethod
    def _cassettes_vides(cls, valeur: object) -> object:
        return None if valeur == "" else valeur

    @field_validator("llm_cassettes")
    @classmethod
    def _cassettes_absolues(cls, chemin: Path | None) -> Path | None:
        if chemin is not None and not chemin.is_absolute():
            raise ValueError(f"LLM_CASSETTES doit être un chemin absolu, pas {chemin}")
        return chemin
