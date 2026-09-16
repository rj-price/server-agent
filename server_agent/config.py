from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: SecretStr
    openrouter_model: str = "google/gemini-2.5-flash"
    telegram_bot_token: SecretStr
    telegram_chat_id: str
    server_health_cmd: str = str(Path(__file__).resolve().parents[1] / "bin" / "server-health")
