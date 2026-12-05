"""OAuth-прокси: изолированные HTTP-тесты с моковым стендом."""
import asyncio
import base64
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from src.app.config import Settings
from src.app.dependencies import get_token_service
from src.app.features.auth.repository import TokenRepository
from src.app.features.auth.schemas import PasswordGrant, RefreshGrant
from src.app.features.auth.service import TokenService
from src.app.lib.stand_client import TIMEOUT_SECONDS
from src.app.main import create_app


def proxy_client(handler, *, stand_url='https://stand.example', client_id='team-id', client_secret='team-secret'):
    app = create_app()
    repo = TokenRepository(stand_url, client_id, client_secret, transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_token_service] = lambda: TokenService(repo)
    return TestClient(app)


def test_password_login_forwards_form_and_server_credentials_only():
    requests = []

    def stand(request):
        requests.append(request)
        return httpx.Response(200, json={'access_token': 'subscriber-token', 'refresh_token': 'refresh'})

    with proxy_client(stand) as client:
        response = client.post('/oauth/token', headers={'Authorization': 'Basic untrusted-client'}, data={
            'grant_type': 'password', 'username': '9000000001', 'password': 'p+@ &пароль',
        })
    assert response.status_code == 200
    assert response.json() == {'access_token': 'subscriber-token', 'refresh_token': 'refresh'}
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert len(requests) == 1
    request = requests[0]
    assert request.method == 'POST' and str(request.url) == 'https://stand.example/oauth/token'
    assert parse_qs(request.content.decode()) == {
        'grant_type': ['password'], 'username': ['9000000001'], 'password': ['p+@ &пароль'],
    }
    expected = base64.b64encode(b'team-id:team-secret').decode()
    assert request.headers['Authorization'] == f'Basic {expected}'
    assert request.extensions['timeout'] == dict.fromkeys(('connect', 'read', 'write', 'pool'), TIMEOUT_SECONDS)
    assert 'team-secret' not in response.text


def test_refresh_is_forwarded_without_password_or_browser_basic_header():
    calls = []

    def stand(request):
        calls.append(request)
        return httpx.Response(200, json={'access_token': 'new-token', 'refresh_token': 'new-refresh'})

    with proxy_client(stand) as client:
        response = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'refresh_token': 'r+1'})
    assert response.status_code == 200
    assert parse_qs(calls[0].content.decode()) == {'grant_type': ['refresh_token'], 'refresh_token': ['r+1']}
    assert response.json()['access_token'] == 'new-token'


@pytest.mark.parametrize(('code', 'message'), [(10003, 'Номер отключён.'), (10030, 'Корпоративный абонент.')])
def test_login_errors_12_and_13_preserve_status_and_code(code, message):
    def stand(request):
        return httpx.Response(403, json={'code': code, 'message': message})

    with proxy_client(stand) as client:
        response = client.post('/oauth/token', data={'grant_type': 'password', 'username': '9000000012', 'password': 'test'})
    assert response.status_code == 403
    assert response.json() == {'code': code, 'message': message}
    assert response.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize('body', [
    'grant_type=password&username=9',
    'grant_type=password&username=9&password=',
    'grant_type=password&username=9&password=p&extra=x',
    'grant_type=password&username=9&username=8&password=p',
    'grant_type=client_credentials',
    'grant_type=refresh_token&refresh_token=',
    'grant_type=refresh_token&refresh_token=r&password=p',
    'grant_type=password&username=%FF&password=p',
    'grant_type=password&username=9&password=' + 'x' * 9000,
    'grant_type=password&username=9&password',
])
def test_invalid_forms_are_rejected_before_network(body):
    calls = []
    with proxy_client(lambda request: calls.append(request)) as client:
        response = client.post('/oauth/token', content=body,
                               headers={'Content-Type': 'application/x-www-form-urlencoded'})
    assert response.status_code == 400
    assert response.json() == {'message': 'Проверьте параметры входа.'}
    assert response.headers['cache-control'] == 'no-store'
    assert not calls


def test_wrong_content_type_is_rejected():
    calls = []
    with proxy_client(lambda request: calls.append(request)) as client:
        response = client.post('/oauth/token', json={'grant_type': 'password', 'username': '9', 'password': 'p'})
    assert response.status_code == 400 and not calls


@pytest.mark.parametrize(('url', 'client_id', 'secret'), [
    ('https://stand.example', '', 'secret'),
    ('https://stand.example', 'team', ''),
    ('file:///etc/passwd', 'team', 'secret'),
    ('https://user:secret@stand.example', 'team', 'secret'),
    ('https://stand.example/?another=host', 'team', 'secret'),
])
def test_missing_or_invalid_configuration_is_safe_and_offline(url, client_id, secret):
    calls = []
    with proxy_client(lambda request: calls.append(request), stand_url=url, client_id=client_id, client_secret=secret) as client:
        response = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'refresh_token': 'r'})
    assert response.status_code == 503
    assert response.json() == {'message': 'Вход временно недоступен.'}
    assert not calls


@pytest.mark.parametrize('upstream', [
    httpx.Response(200, text='<html>secret detail</html>'),
    httpx.Response(200, content=b'{bad-json', headers={'Content-Type': 'application/json'}),
    httpx.Response(200, json=['not an object']),
])
def test_unexpected_response_is_not_forwarded(upstream):
    with proxy_client(lambda request: upstream) as client:
        response = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'refresh_token': 'r'})
    assert response.status_code == 502
    assert response.json() == {'message': 'Стенд вернул неожиданный ответ.'}
    assert 'secret detail' not in response.text


def test_network_error_does_not_expose_credentials_or_exception():
    def stand(request):
        raise httpx.ConnectError('team-secret and subscriber-password', request=request)

    with proxy_client(stand) as client:
        response = client.post('/oauth/token', data={'grant_type': 'password', 'username': '9', 'password': 'subscriber-password'})
    assert response.status_code == 502
    assert response.json() == {'message': 'Не удалось связаться со стендом.'}
    assert 'secret' not in response.text and 'password' not in response.text


def test_total_timeout_is_enforced_even_when_transport_stalls(monkeypatch):
    monkeypatch.setattr('src.app.features.auth.repository.TIMEOUT_SECONDS', 0.01)

    async def slow_stand(request):
        await asyncio.sleep(0.1)
        return httpx.Response(200, json={'access_token': 'too-late'})

    with proxy_client(slow_stand) as client:
        response = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'refresh_token': 'r'})
    assert response.status_code == 502
    assert response.json()['message'] == 'Не удалось связаться со стендом.'


def test_credentials_are_hidden_in_representations():
    settings = Settings(client_secret='server-secret')
    assert settings.client_secret.get_secret_value() == 'server-secret'
    assert 'server-secret' not in repr(settings)
    assert 'hidden-password' not in repr(PasswordGrant(grant_type='password', username='u', password='hidden-password'))
    assert 'hidden-refresh' not in repr(RefreshGrant(grant_type='refresh_token', refresh_token='hidden-refresh'))


def test_upstream_server_error_is_not_forwarded_with_internal_details():
    upstream = httpx.Response(500, json={'message': 'internal token team-secret'})
    with proxy_client(lambda request: upstream) as client:
        response = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'refresh_token': 'r'})
    assert response.status_code == 502
    assert response.json() == {'message': 'Стенд временно недоступен.'}
    assert 'team-secret' not in response.text


def test_configured_auth_dependency_reads_server_settings():
    settings = Settings(stand_url='https://stand.example', client_id='team', client_secret='sentinel-password-123')
    service = get_token_service(settings)
    assert service.repository.stand_url == 'https://stand.example'
    assert service.repository.client_id == 'team'
    assert service.repository.client_secret == 'sentinel-password-123'
    assert 'sentinel-password-123' not in repr(settings)
