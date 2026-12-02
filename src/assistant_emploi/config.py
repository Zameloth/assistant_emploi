from pydantic import Field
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
