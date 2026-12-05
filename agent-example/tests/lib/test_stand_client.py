import asyncio
import json
from decimal import Decimal

import httpx
import pytest

from src.app.lib.stand_client import StandClient, StandError


def test_all_wrappers_preserve_token_and_use_ten_second_timeout():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'ok': True})

    client = StandClient('Bearer unmodified.access.token', 'https://stand.example',
                         transport=httpx.MockTransport(handler))

    async def run():
        await client.profile()
        await client.kb_search('как подключить интернет?')
        await client.payment_link(Decimal('193.01'))
        await client.handoff('резюме', 'вопрос', ['баланс'], 'internet')

    asyncio.run(run())
    assert [(r.method, r.url.path) for r in calls] == [
        ('GET', '/profile'), ('GET', '/kb/search'), ('POST', '/payment/link'), ('POST', '/handoff'),
    ]
    assert all(r.headers['Authorization'] == 'Bearer unmodified.access.token' for r in calls)
    assert all(set(r.extensions['timeout'].values()) == {10.0} for r in calls)
    assert calls[1].url.params['q'] == 'как подключить интернет?'
    assert calls[1].url.params['limit'] == '5'
    assert json.loads(calls[2].content) == {'amount': 193.01}
    assert json.loads(calls[3].content) == {
        'summary': 'резюме', 'question': 'вопрос', 'checked': ['баланс'], 'intent': 'internet',
    }
    assert not any('/pay' in r.url.path and r.url.path != '/payment/link' for r in calls)
    assert not any('/sms' in r.url.path for r in calls)


def test_stand_message_and_error_code_are_available():
    transport = httpx.MockTransport(lambda request: httpx.Response(
        401, json={'code': 10121, 'message': 'Сессия истекла. Войдите заново.'}))
    client = StandClient('Bearer expired', 'https://stand.example', transport=transport)
    with pytest.raises(StandError) as caught:
        asyncio.run(client.profile())
    assert caught.value.status == 401
    assert caught.value.code == 10121
    assert caught.value.user_message == 'Сессия истекла. Войдите заново.'


def test_timeout_and_network_failure_are_not_leaked():
    def timeout(request):
        raise httpx.ReadTimeout('private token', request=request)

    client = StandClient('Bearer secret', 'https://stand.example', transport=httpx.MockTransport(timeout))
    with pytest.raises(StandError) as caught:
        asyncio.run(client.profile())
    assert 'вовремя' in caught.value.user_message
    assert 'secret' not in caught.value.user_message


def test_overall_deadline_even_when_transport_remains_busy(monkeypatch):
    import src.app.lib.stand_client as stand_client
    monkeypatch.setattr(stand_client, 'TIMEOUT_SECONDS', 0.01)

    async def slow_handler(request):
        await asyncio.sleep(0.1)
        return httpx.Response(200, json={'ok': True})

    client = StandClient('Bearer test', 'https://stand.example',
                         transport=httpx.MockTransport(slow_handler))
    with pytest.raises(StandError, match='не ответил вовремя'):
        asyncio.run(client.profile())


def test_unstructured_error_and_invalid_json_have_safe_text():
    for response in (httpx.Response(503, text='internal secret'), httpx.Response(200, text='not JSON')):
        client = StandClient('Bearer test', 'https://stand.example',
                             transport=httpx.MockTransport(lambda request: response))
        with pytest.raises(StandError) as caught:
            asyncio.run(client.profile())
        assert 'secret' not in caught.value.user_message
