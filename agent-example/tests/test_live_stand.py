"""Необязательный read-only прогон на стенде организаторов.

RUN_LIVE_STAND_TESTS=1 STAND_URL=... CLIENT_ID=... CLIENT_SECRET=... pytest ...
Аккаунты должны находиться в исходном состоянии. Тест НЕ вызывает /reset,
/services, /sms, /payment и не создаёт обращения. Вход 12/13 проверяется
также компонентными тестами фронтенда с ответами стенда.
"""
import asyncio
import os

import httpx
import pytest

from src.app.features.account.service import charges_event
from src.app.features.internet.service import diagnose_internet
from src.app.lib.stand_client import StandClient

pytestmark = pytest.mark.skipif(
    os.getenv('RUN_LIVE_STAND_TESTS') != '1',
    reason='Для живого стенда явно задайте RUN_LIVE_STAND_TESTS=1 и доступ команды',
)


@pytest.mark.parametrize(('msisdn', 'expected'), [
    ('9000000001', 'regional_restriction'),
    ('9000000002', 'sim_cooling'),
    ('9000000003', 'subscription_fee'),
    ('9000000004', 'data_exhausted'),
    ('9000000005', 'negative_balance'),
    ('9000000006', 'mobile_internet_missing'),
    ('9000000007', 'accessible_internet'),
    ('9000000008', 'all_clear'),
    ('9000000009', 'negative_balance'),
    ('9000000010', 'sim_cooling'),
    ('9000000011', 'subscriptions'),
    ('9000000012', 10003),
    ('9000000013', 10030),
])
def test_live_subscriber(msisdn, expected):
    url = os.getenv('STAND_URL', '').rstrip('/')
    client_id = os.getenv('CLIENT_ID', '')
    client_secret = os.getenv('CLIENT_SECRET', '')
    if not all((url, client_id, client_secret)):
        pytest.fail('Нужны STAND_URL, CLIENT_ID и CLIENT_SECRET')
    with httpx.Client(base_url=url, timeout=10, follow_redirects=False) as client:
        response = client.post('/oauth/token', auth=(client_id, client_secret), data={
            'grant_type': 'password', 'username': msisdn, 'password': 'motiv2026',
        })
    if isinstance(expected, int):
        assert response.status_code == 403
        assert response.json()['code'] == expected
        return
    assert response.status_code == 200
    token = response.json()['access_token']
    profile = asyncio.run(StandClient(f'Bearer {token}', url).profile())
    if expected == 'subscriptions':
        event = charges_event(profile)
        assert event['type'] == 'card'
        assert event['rows']
    else:
        assert diagnose_internet(profile).reason == expected
