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

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str,
                 *, transport: httpx.AsyncBaseTransport | None = None,
                 observe_usage: Callable[[object], None] | None = None):
        self.base_url = base_url.strip().rstrip('/')
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.transport = transport
        self.observe_usage = observe_usage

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
        usage = None
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(base_url=self.base_url, timeout=timeout,
                                             transport=self.transport) as client:
                    response = await client.post('/chat/completions', headers=headers, json=payload)
                    response.raise_for_status()
                    body = response.json()
                    usage = body.get('usage') if isinstance(body, dict) else None
                    choice = body['choices'][0]
                    if choice.get('finish_reason') not in (None, 'stop'):
                        raise LLMError('Модель не завершила ответ')
                    content = choice['message']['content']
                    if not isinstance(content, str):
                        raise LLMError('Модель вернула некорректный ответ')
                    return content
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            raise LLMError(f'API модели вернул HTTP {code}', status_code=code) from exc
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError('Модель недоступна или вернула некорректный ответ') from exc
        finally:
            if self.observe_usage is not None:
                self.observe_usage(usage)

    async def complete_json(self, messages: list[dict], validate: Callable[[dict], T],
                            *, max_tokens: int) -> T:
        """Две попытки: JSON и его бизнес-схема проверяются до возврата."""
        if not self.available:
            raise LLMError('Модель не настроена. Проверьте LLM_BASE_URL и LLM_MODEL.')
        last_status = None
        for _ in range(2):
            try:
                raw = await self.complete(messages, json_mode=True, max_tokens=max_tokens, timeout=15)
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError('Ожидался JSON-объект')
                return validate(data)
            except LLMError as exc:
                if exc.status_code in (401, 403, 404):
                    raise
                last_status = exc.status_code
            except (ValueError, TypeError):
                last_status = None
        if last_status is not None:
            raise LLMError(f'API модели вернул HTTP {last_status}', status_code=last_status)
        raise LLMError('Модель недоступна или вернула некорректный ответ.')
