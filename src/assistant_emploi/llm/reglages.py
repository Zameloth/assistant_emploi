from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from assistant_emploi.llm.ports import Etage


class ReglagesLLM(BaseSettings):
    """Configuration du socle LLM, lue dans l'environnement (voir `.env.example`).

    `LLM_MODE` vaut `cassette` par défaut : sans configuration, aucun appel payant n'est possible.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_mode: Literal["reel", "cassette", "enregistrement"] = "cassette"
    llm_cassettes: Path = Path("cassettes")
    llm_modele_triage: str = "anthropic/claude-haiku-5.5"
    llm_modele_redaction: str = "anthropic/claude-sonnet-5.5"
    openrouter_api_key: SecretStr | None = None

    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

    @property
    def modeles(self) -> dict[Etage, str]:
        return {Etage.TRIAGE: self.llm_modele_triage, Etage.REDACTION: self.llm_modele_redaction}
