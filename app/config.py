from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from an optional .env file."""

    bot_token: str
    database_path: Path = Path("data/bot.db")
    timezone: str = "Europe/Moscow"
    default_daily_time: str = "20:00"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")
