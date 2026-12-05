"""Сборка зависимостей на каждый HTTP-запрос."""
from fastapi import Depends, Header

from .config import Settings, get_settings
from .features.auth.repository import TokenRepository
from .features.auth.service import TokenService
from .features.chat.classifier import build_classifier
from .features.chat.repository import SubscriberRepository
from .features.chat.service import ChatService
from .lib.llm_client import LLMClient
from .lib.stand_client import StandClient


def get_chat_service(authorization: str | None = Header(default=None),
                     settings: Settings = Depends(get_settings)) -> ChatService:
    stand = StandClient(authorization or '', settings.stand_url)
    model = LLMClient(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
    return ChatService(SubscriberRepository(stand), model, settings.sim_verification_url,
                       authorization=authorization, whitelist_url=settings.regional_whitelist_url,
                       classifier=build_classifier(settings, model))


def get_token_service(settings: Settings = Depends(get_settings)) -> TokenService:
    repository = TokenRepository(settings.stand_url, settings.client_id,
                                 settings.client_secret.get_secret_value())
    return TokenService(repository)
