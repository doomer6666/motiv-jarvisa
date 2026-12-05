"""Единственная точка доступа агента к API стенда.

В конструктор передаётся заголовок Authorization целиком; он пересылается без
изменений. В этом клиенте намеренно нет методов оплаты, чтения SMS или изменения
услуг: эти действия выполняются человеком через приложение.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import httpx

from src.app.shared.guard import check_stand_call, require_bearer

TIMEOUT_SECONDS = 10.0


class StandError(Exception):
    """Ошибка, текст которой безопасно показать абоненту."""

    def __init__(self, message: str, *, code: Any = None, status: int | None = None):
        super().__init__(message)
        self.user_message = message
        self.code = code
        self.status = status


def _stand_error(status: int, body: Any) -> StandError:
    data = body if isinstance(body, dict) else {}
    message = data.get('message')
    code = data.get('code')
    if not isinstance(message, str) or not message.strip():
        if code == 10121 or status == 401:
            message = 'Сессия истекла или недействительна. Войдите заново.'
        else:
            message = 'Не удалось получить данные. Пожалуйста, попробуйте позже.'
    return StandError(message.strip(), code=code, status=status)


class StandClient:
    def __init__(self, token: str, base_url: str,
                 *, transport: httpx.AsyncBaseTransport | None = None):
        self.token = token
        self.base_url = base_url.rstrip('/')
        self.transport = transport

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict:
        # Запрет на опасные операции действует и при прямом вызове _request.
        check_stand_call(method, path, params=kwargs.get('params'), body=kwargs.get('json'),
                         extra=bool(set(kwargs) - {'params', 'json'}))
        authorization = require_bearer(self.token)
        try:
            # HTTPX ограничивает отдельные фазы, общий deadline дополнительно
            # ограничивает всё обращение к стенду десятью секундами.
            async with asyncio.timeout(TIMEOUT_SECONDS):
                async with httpx.AsyncClient(
                    base_url=self.base_url,
                    timeout=TIMEOUT_SECONDS,
                    transport=self.transport,
                    follow_redirects=False,
                ) as client:
                    response = await client.request(
                        method, path, headers={'Authorization': authorization}, **kwargs
                    )
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise StandError('Сервис не ответил вовремя. Пожалуйста, попробуйте позже.') from exc
        except httpx.HTTPError as exc:
            raise StandError('Сервис временно недоступен. Пожалуйста, попробуйте позже.') from exc

        try:
            body = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            raise _stand_error(response.status_code, body)
        if not isinstance(body, dict):
            raise StandError('Сервис вернул некорректные данные. Пожалуйста, попробуйте позже.')
        return body

    async def profile(self) -> dict:
        return await self._request('GET', '/profile')

    async def kb_search(self, q: str) -> dict:
        return await self._request('GET', '/kb/search', params={'q': q, 'limit': 5})

    async def payment_link(self, amount: Decimal | float | int) -> dict:
        # Только выдача ссылки. Оплата производится человеком на стороне стенда.
        return await self._request('POST', '/payment/link', json={'amount': float(amount)})

    async def handoff(self, summary: str, question: str, checked: list[str] | None,
                      intent: str | None) -> dict:
        return await self._request('POST', '/handoff', json={
            'summary': summary, 'question': question, 'checked': checked, 'intent': intent,
        })
