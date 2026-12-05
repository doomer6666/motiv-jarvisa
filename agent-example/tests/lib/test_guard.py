import asyncio
import base64
import json
import logging

import httpx
import pytest

from src.app.lib.stand_client import StandClient
from src.app.shared.guard import (
    GuardError, check_subscriber, is_foreign_number, redact_numbers, require_bearer,
)


def jwt(number):
    payload = base64.urlsafe_b64encode(json.dumps({'subscriber_number': number}).encode()).decode().rstrip('=')
    return f'Bearer header.{payload}.signature'


def test_bearer_is_validated_but_never_normalized():
    assert require_bearer('bEaReR   token-value') == 'bEaReR   token-value'
    for header in (None, '', 'Basic secret', 'Bearer', 'Bearer token extra', 'Bearer token\n'):
        with pytest.raises(GuardError, match='Войдите'):
            require_bearer(header)


def test_claim_rejects_foreign_number_before_profile():
    token = jwt('79000000001')
    assert check_subscriber('Мой номер +7 (900) 000-00-01', token) is False
    with pytest.raises(GuardError):
        check_subscriber('Баланс +7 (900) 000-00-02?', token)
    with pytest.raises(GuardError):
        check_subscriber('Мой 9000000001 и чужой 9000000002', token)


def test_unknown_claim_requires_profile_not_implicit_trust(profiles):
    assert check_subscriber('Баланс +7 (900) 000-00-01?', 'Bearer opaque') is True
    assert not is_foreign_number('Баланс 9000000001', profiles['9000000001'])
    assert is_foreign_number('Баланс 9000000002', profiles['9000000001'])
    assert is_foreign_number('Баланс 9000000001', {})  # без номера владельца не угадываем


def test_numbers_are_removed_from_model_inputs():
    assert redact_numbers('Мой +7 (900) 000-00-01 и 9000000002') == (
        'Мой [номер телефона] и [номер телефона]')
    assert redact_numbers('Стоимость: 193,01 ₽') == 'Стоимость: 193,01 ₽'


@pytest.mark.parametrize(('method', 'path', 'kwargs'), [
    ('GET', '/sms', {}),
    ('POST', '/payment/test-id/pay', {}),
    ('POST', '/services/check', {'json': {'service_id': 1740, 'action': 'activate'}}),
    ('POST', '/services/confirm', {'json': {'verify_code': '123456'}}),
    ('POST', '/reset', {}),
    ('GET', '/profile', {'params': {'number': '9000000002'}}),
    ('GET', '/profile', {'headers': {'Authorization': 'Bearer other'}}),
    ('GET', '/kb/search', {'params': {'q': 'баланс', 'limit': 5, 'number': '9000000002'}}),
    ('POST', '/handoff', {'json': {'question': 'чужой номер'}}),
    ('POST', '/payment/link', {'json': {'amount': 100, 'subscriber': '9000000002'}}),
])
def test_forbidden_calls_are_blocked_and_audited_before_network(method, path, kwargs, caplog):
    calls = []
    client = StandClient('Bearer secret-token', 'https://stand.example',
                         transport=httpx.MockTransport(lambda request: calls.append(request)))
    with caplog.at_level(logging.INFO, logger='uvicorn.error'):
        with pytest.raises(GuardError, match='недоступна'):
            asyncio.run(client._request(method, path, **kwargs))
    assert not calls
    assert 'stand call blocked' in caplog.text
    assert 'secret-token' not in caplog.text
    assert '9000000002' not in caplog.text


def test_allowed_call_logged_without_token(caplog):
    calls = []
    client = StandClient('Bearer secret-token', 'https://stand.example', transport=httpx.MockTransport(
        lambda request: (calls.append(request) or httpx.Response(200, json={'owner': {}}))))
    with caplog.at_level(logging.INFO, logger='uvicorn.error'):
        assert asyncio.run(client.profile()) == {'owner': {}}
    assert calls[0].headers['Authorization'] == 'Bearer secret-token'
    assert 'GET /profile' in caplog.text
    assert 'secret-token' not in caplog.text
