"""Границы сессии и разрешённых вызовов стенда.

JWT здесь не используется для авторизации: его непроверенное поле может только
рано отклонить запрос. Профиль определяет и проверяет сам стенд по токену.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any

_AUDIT = logging.getLogger('uvicorn.error')
_PHONE = re.compile(
    r'(?<![0-9])(?:'
    r'(?:\+?7|8)[\s()\-]*[0-9](?:[\s()\-]*[0-9]){9}'
    r'|[0-9]{10}'
    r'|[0-9]{3}[\s\-]+[0-9]{3}[\s\-]+[0-9]{2}[\s\-]+[0-9]{2}'
    r')(?![0-9])'
)


class GuardError(RuntimeError):
    """Ошибка, текст которой можно показать абоненту."""


def require_bearer(header: str | None) -> str:
    parts = header.split() if isinstance(header, str) else []
    if len(parts) != 2 or parts[0].lower() != 'bearer' or '\n' in header or '\r' in header:
        raise GuardError('Войдите в приложение снова, чтобы продолжить.')
    return header  # не изменяем переданный заголовок


def requested_phone_numbers(text: str) -> set[str]:
    return {re.sub(r'[^0-9]', '', match.group())[-10:] for match in _PHONE.finditer(text)}


def redact_numbers(text: str) -> str:
    return _PHONE.sub('[номер телефона]', text)


def _token_number(authorization: str) -> str | None:
    try:
        payload = authorization.split()[1].split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        digits = re.sub(r'[^0-9]', '', str(claims['subscriber_number']))
        return digits[-10:] if len(digits) >= 10 else None
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def check_subscriber(text: str, authorization: str) -> bool:
    """Отклонить несовпадение с JWT; True — номер нужно сверить по профилю."""
    requested = requested_phone_numbers(text)
    if not requested:
        return False
    claimed = _token_number(authorization)
    if claimed is None:
        return True
    if requested != {claimed}:
        raise GuardError('Я могу проверить данные только по номеру текущей сессии.')
    return False


def is_foreign_number(text: str, profile: dict) -> bool:
    requested = requested_phone_numbers(text)
    if not requested:
        return False
    owner = profile.get('owner')
    owner = owner if isinstance(owner, dict) else {}
    value = owner.get('msisdn') or owner.get('subscriber_number') or owner.get('username')
    digits = re.sub(r'[^0-9]', '', str(value or ''))
    return len(digits) < 10 or requested != {digits[-10:]}


def check_stand_call(method: str, path: str, *, params: Any = None, body: Any = None,
                     extra: bool = False) -> None:
    """Только чтение, выдача ссылки и ручное обращение; никакой оплаты/SMS/услуг."""
    allowed = not extra and (
        (method == 'GET' and path == '/profile' and params is None and body is None)
        or (method == 'GET' and path == '/kb/search' and isinstance(params, dict)
            and set(params) == {'q', 'limit'} and body is None)
        or (method == 'POST' and path == '/payment/link' and params is None
            and isinstance(body, dict) and set(body) == {'amount'})
        or (method == 'POST' and path == '/handoff' and params is None
            and isinstance(body, dict) and set(body) == {'summary', 'question', 'checked', 'intent'})
    )
    if not allowed:
        _AUDIT.warning('stand call blocked')
        raise GuardError('Агенту недоступна эта операция со стендом.')
    _AUDIT.info('stand call allowed: %s %s', method, path)
