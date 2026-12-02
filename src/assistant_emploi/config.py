from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration lue dans l'environnement (voir `.env.example`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://assistant:assistant@localhost:5432/assistant_emploi"

    # Fenêtre glissante de la déduplication floue, depuis la dernière vue de l'Offre.
    fenetre_deduplication_jours: int = Field(default=30, ge=30, le=45)
