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

    # Authentification (ADR 0003). `tailscale` par défaut : sans configuration, tout est refusé.
    auth_mode: Literal["tailscale", "dev", "demo"] = "tailscale"
    tailscale_login: str | None = None

    # Socle LLM. `cassette` par défaut : sans configuration, aucun appel payant n'est possible.
    llm_mode: Literal["reel", "cassette", "enregistrement"] = "cassette"
    # Absolu : le package est installé hors du dépôt dans l'image, le répertoire courant varie.
    llm_cassettes: Path | None = None
    llm_modele_triage: str = "anthropic/claude-haiku-5.5"
    llm_modele_redaction: str = "anthropic/claude-sonnet-5.5"
    openrouter_api_key: SecretStr | None = None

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
