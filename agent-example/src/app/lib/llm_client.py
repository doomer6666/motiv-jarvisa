"""OpenAI-совместимый клиент: обычные и проверяемые JSON-ответы."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import TypeVar

import httpx

T = TypeVar('T')


class LLMError(RuntimeError):
    """Безопасное сообщение об ошибке модели."""


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str,
                 *, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.strip().rstrip('/')
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.transport = transport

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.model)

    async def complete(self, messages: list[dict], *, json_mode: bool = False,
                       max_tokens: int = 600, timeout: float = 30) -> str:
        if not self.available:
            raise LLMError('Модель не настроена')
        headers = {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}
        payload = {'model': self.model, 'messages': messages,
                   'temperature': 0 if json_mode else 0.2, 'max_tokens': max_tokens}
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}
        if self.base_url == 'https://openrouter.ai/api/v1':
            payload['reasoning'] = {'enabled': False}
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(base_url=self.base_url, timeout=timeout,
                                             transport=self.transport) as client:
                    response = await client.post('/chat/completions', headers=headers, json=payload)
                    response.raise_for_status()
                    choice = response.json()['choices'][0]
                    if choice.get('finish_reason') not in (None, 'stop'):
                        raise LLMError('Модель не завершила ответ')
                    content = choice['message']['content']
                    if not isinstance(content, str):
                        raise LLMError('Модель вернула некорректный ответ')
                    return content
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError('Модель недоступна или вернула некорректный ответ') from exc

    async def complete_json(self, messages: list[dict], validate: Callable[[dict], T],
                            *, max_tokens: int) -> T:
        """Две попытки: JSON и его бизнес-схема проверяются до возврата."""
        if not self.available:
            raise LLMError('Модель не настроена. Проверьте LLM_BASE_URL и LLM_MODEL.')
        for _ in range(2):
            try:
                raw = await self.complete(messages, json_mode=True, max_tokens=max_tokens, timeout=15)
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError('Ожидался JSON-объект')
                return validate(data)
            except (LLMError, ValueError, TypeError):
                continue
        raise LLMError('Модель недоступна или вернула некорректный ответ.')
