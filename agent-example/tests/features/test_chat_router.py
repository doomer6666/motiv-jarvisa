"""Проверяем только HTTP/SSE-контракт, подменяя сервис моковым агентом."""
import json

import pytest
from fastapi import Header
from fastapi.testclient import TestClient

from src.app.config import Settings
from src.app.dependencies import get_chat_service
from src.app.lib.stand_client import StandClient, StandError
from src.app.main import create_app


class MockAgent:
    def __init__(self, events=(), error=None):
        self.mock_events = events
        self.error = error
        self.requests = []
        self.tokens = []

    async def events(self, body):
        self.requests.append(body.model_dump())
        for event in self.mock_events:
            yield event
        if self.error:
            raise self.error


@pytest.fixture
def agent_client():
    app = create_app()
    agent = MockAgent()

    def override(authorization: str = Header(...)):
        agent.tokens.append(authorization)
        return agent

    app.dependency_overrides[get_chat_service] = override
    with TestClient(app) as client:
        yield client, agent
    app.dependency_overrides.clear()


def read_events(response):
    return [json.loads(chunk.removeprefix('data: '))
            for chunk in response.text.split('\n\n') if chunk.startswith('data: ')]


def test_streams_mock_agent_events_and_passes_request(agent_client):
    client, agent = agent_client
    agent.mock_events = [
        {'type': 'status', 'label': 'Проверяю…'},
        {'type': 'message', 'text': 'Моковый ответ агента.', 'buttons': [
            {'kind': 'topup', 'label': 'Пополнить на 193,01 ₽', 'amount': 193.01},
        ]},
        {'type': 'card', 'title': 'Баланс', 'rows': [{'label': 'Осталось', 'value': '4,5 ГБ'}]},
        {'type': 'handoff', 'summary': 'Передать вопрос', 'question': 'Не работает интернет',
         'checked': ['баланс'], 'intent': 'internet'},
    ]
    request = {'message': 'Не работает интернет', 'history': [{'role': 'user', 'content': 'Привет'}]}
    response = client.post('/chat', headers={'Authorization': 'Bearer token-as-is'}, json=request)
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/event-stream')
    assert response.headers['cache-control'] == 'no-cache'
    assert read_events(response) == agent.mock_events
    assert agent.requests == [request]
    assert agent.tokens == ['Bearer token-as-is']


def test_stand_error_from_mock_is_an_sse_error(agent_client):
    client, agent = agent_client
    agent.error = StandError('Сессия истекла.', code=10121, status=401)
    response = client.post('/chat', headers={'Authorization': 'Bearer expired'}, json={'message': 'Баланс'})
    assert read_events(response) == [{'type': 'error', 'text': 'Сессия истекла.'}]


def test_unexpected_failure_does_not_leak_details(agent_client, caplog):
    client, agent = agent_client
    agent.error = RuntimeError('secret-token-and-private-url')
    response = client.post('/chat', headers={'Authorization': 'Bearer test'}, json={'message': 'Баланс'})
    assert read_events(response) == [{'type': 'error', 'text': 'Не удалось обработать запрос. Попробуйте позже.'}]
    assert 'secret' not in response.text
    assert 'secret' not in caplog.text


def test_invalid_event_from_mock_agent_is_not_sent(agent_client):
    client, agent = agent_client
    agent.mock_events = [{'type': 'message', 'text': 'Первый ответ.'}, {'type': 'unknown', 'text': 'Ошибка'}]
    response = client.post('/chat', headers={'Authorization': 'Bearer test'}, json={'message': 'Привет'})
    assert read_events(response) == [
        {'type': 'message', 'text': 'Первый ответ.'},
        {'type': 'error', 'text': 'Не удалось обработать запрос. Попробуйте позже.'},
    ]


def test_http_input_validation_and_proactive(agent_client):
    client, agent = agent_client
    for body in ({'history': []}, {'message': []}, {'message': 'x' * 4001}):
        response = client.post('/chat', headers={'Authorization': 'Bearer x'}, json=body)
        assert response.status_code == 200
        assert read_events(response) == [{'type': 'error',
                                          'text': 'Проверьте формат сообщения и повторите отправку.'}]
    assert not agent.requests
    assert client.get('/health').json() == {'ok': True}
    assert client.post('/chat/proactive', headers={'Authorization': 'Bearer x'}).json() is None


def test_missing_auth_is_reported_as_sse_error():
    with TestClient(create_app()) as client:
        response = client.post('/chat', json={'message': 'Баланс'})
    assert response.status_code == 200
    assert read_events(response) == [{'type': 'error', 'text': 'Войдите в приложение снова, чтобы продолжить.'}]


def test_real_dependency_wires_token_to_repository(profiles, monkeypatch):
    tokens = []

    async def fake_profile(self):
        tokens.append(self.token)
        return profiles['9000000003']

    monkeypatch.setattr(StandClient, 'profile', fake_profile)
    with TestClient(create_app()) as client:
        response = client.post('/chat', headers={'Authorization': 'Bearer subscriber-123'},
                               json={'message': 'Не работает интернет'})
    assert tokens == ['Bearer subscriber-123']
    assert '193,01 ₽' in read_events(response)[-1]['text']


def test_new_service_per_request_and_configured_clients():
    settings = Settings(stand_url='https://stand.example', llm_base_url='https://model.example/v1',
                        llm_api_key='key', llm_model='model', sim_verification_url='https://verify.example')
    first = get_chat_service('Bearer first', settings)
    second = get_chat_service('Bearer second', settings)
    assert first is not second and first.repository is not second.repository
    assert first.repository.client.token == 'Bearer first'
    assert second.repository.client.token == 'Bearer second'
    assert first.repository.client.base_url == 'https://stand.example'
    assert first.model.available and first.model.model == 'model'
    assert first.verification_url == 'https://verify.example'
