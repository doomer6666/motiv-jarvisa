"""Настройки берутся из переменных окружения."""
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    stand_url: str = 'http://localhost:8080'
    client_id: str = ''
    client_secret: SecretStr = SecretStr('')
    llm_base_url: str = ''
    llm_api_key: str = ''
    llm_model: str = ''
    sim_verification_url: str = ''
    regional_whitelist_url: str = ''

    model_config = SettingsConfigDict(extra='ignore')


@lru_cache
def get_settings() -> Settings:
    return Settings()
