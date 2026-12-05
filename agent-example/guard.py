"""Restrict calls and discard explicit numbers outside the subscriber's session."""

import base64
import json
import logging
import re


_AUDIT = logging.getLogger("uvicorn.error")
_PHONE = re.compile(r"(?<!\d)(?:(?:\+?7|8)[ -]*)?\(?9\d{2}\)?[ -]*\d{3}[ -]*\d{2}[ -]*\d{2}(?!\d)")


class GuardError(RuntimeError):
    """Request outside the current subscriber session or agent permissions."""


def require_bearer(header: str | None) -> str:
    parts = header.split() if header else []
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise GuardError("Войдите в приложение снова, чтобы продолжить.")
    return f"Bearer {parts[1]}"


def _subscriber_number(authorization: str) -> str | None:
    # This claim is used only to compare text. The stand authenticates the
    # unchanged token and determines which subscriber data it can return.
    try:
        payload = authorization.split(" ", 1)[1].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return _normalize_number(str(claims["subscriber_number"]))
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def _normalize_number(text: str) -> str:
    return re.sub(r"\D", "", text)[-10:]


def check_subscriber(text: str, authorization: str) -> None:
    numbers = {_normalize_number(match) for match in _PHONE.findall(text)}
    if numbers and numbers != {_subscriber_number(authorization)}:
        raise GuardError("Я могу проверить данные только по номеру текущей сессии.")


def redact_numbers(text: str) -> str:
    return _PHONE.sub("[номер телефона]", text)


def check_stand_call(method: str, path: str, params: dict | None) -> None:
    allowed = method == "GET" and (
        (path == "/profile" and params is None)
        or (path == "/kb/search" and params is not None and set(params) == {"q", "limit"})
    )
    if not allowed:
        _AUDIT.warning("stand call blocked")
        raise GuardError("Агенту недоступна эта операция со стендом.")
    _AUDIT.info("stand call allowed: %s %s", method, path)
