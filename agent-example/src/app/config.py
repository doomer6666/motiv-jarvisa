"""Настройки берутся из переменных окружения."""
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    stand_url: str = 'http://localhost:8080'
    client_id: str = ''
    client_secret: SecretStr = SecretStr('')
    llm_base_url: str = ''
    llm_api_key: str = ''
    llm_model: str = ''
    llm_fallback_model: str = ''
    llm_fallback_confidence: float = Field(default=0.75, ge=0, le=1)
    llm_input_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    llm_output_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    llm_fallback_input_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    llm_fallback_output_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    sim_verification_url: str = ''
    regional_whitelist_url: str = ''

    model_config = SettingsConfigDict(extra='ignore')

    @field_validator(
        'llm_input_usd_per_million', 'llm_output_usd_per_million',
        'llm_fallback_input_usd_per_million', 'llm_fallback_output_usd_per_million',
        mode='before',
    )
    @classmethod
    def empty_rate_is_unknown(cls, value: object) -> object:
        return None if value == '' else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
