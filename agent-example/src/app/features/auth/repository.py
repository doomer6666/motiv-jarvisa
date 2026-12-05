"""Обмен OAuth-формы со стендом; учетные данные команды остаются на сервере."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx

from src.app.lib.stand_client import TIMEOUT_SECONDS
from .errors import TokenProxyError
from .schemas import PasswordGrant, RefreshGrant


@dataclass(frozen=True)
class TokenResponse:
    status: int
    content: bytes


class TokenRepository:
    def __init__(self, stand_url: str, client_id: str, client_secret: str, *,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.stand_url = stand_url.rstrip('/')
        self.client_id = client_id
        self.client_secret = client_secret
        self.transport = transport

    async def exchange(self, grant: PasswordGrant | RefreshGrant) -> TokenResponse:
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, transport=self.transport,
                                             follow_redirects=False) as client:
                    response = await client.post(
                        f'{self.stand_url}/oauth/token',
                        data=grant.model_dump(),
                        auth=(self.client_id, self.client_secret),
                    )
        except (TimeoutError, httpx.RequestError, httpx.InvalidURL):
            # Никогда не возвращать текст исключения: в нём могут быть данные запроса.
            raise TokenProxyError(502, 'Не удалось связаться со стендом.') from None

        if response.status_code >= 500:
            # Внутренняя ошибка стенда может содержать служебные детали или секреты.
            raise TokenProxyError(502, 'Стенд временно недоступен.')
        media_type = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
        try:
            body = response.json()
        except ValueError:
            body = None
        if media_type != 'application/json' or not isinstance(body, dict):
            raise TokenProxyError(502, 'Стенд вернул неожиданный ответ.')
        return TokenResponse(response.status_code, response.content)
