from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration lue dans l'environnement (voir `.env.example`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Délai sans heartbeat au-delà duquel un worker est considéré mort et ses travaux repris.
    # Large : du code synchrone peut bloquer la boucle asyncio d'un worker bien vivant.
    delai_worker_mort: float = 300.0

    database_url: str = "postgresql+psycopg://assistant:assistant@localhost:5432/assistant_emploi"

    # Fenêtre glissante de la déduplication floue, depuis la dernière vue de l'Offre.
    fenetre_deduplication_jours: int = Field(default=30, ge=30, le=45)

    # Socle LLM. `cassette` par défaut : sans configuration, aucun appel payant n'est possible.
    llm_mode: Literal["reel", "cassette", "enregistrement"] = "cassette"
    # Absolu : le package est installé hors du dépôt dans l'image, le répertoire courant varie.
    llm_cassettes: Path | None = None
    llm_modele_triage: str = "anthropic/claude-haiku-5.5"
    llm_modele_redaction: str = "anthropic/claude-sonnet-5.5"
    openrouter_api_key: SecretStr | None = None

    # Service Dépôt (ADR 0001). Le clone vit sur un volume ; vide, il est cloné au démarrage
    # depuis `depot_distant` avec la deploy key (clé privée SSH encodée en base64).
    depot_clone: Path = Path("/depot")
    depot_distant: str | None = None
    depot_deploy_key: SecretStr | None = None
    depot_intervalle_pull: float = 300.0
    # L'API interne du service Dépôt, pour web et worker.
    depot_api_url: str = "http://depot:8000"

    # Traces OTel vers Langfuse : exportées seulement si les trois sont renseignés.
    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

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
