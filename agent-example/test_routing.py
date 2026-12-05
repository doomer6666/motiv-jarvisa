"""Проверки прежней точки запуска тестов после переноса кода в src/app.

Полный набор сценариев находится в tests/features/ и tests/lib/. Этот файл
намеренно не обращается к удалённым атрибутам main.httpx, main.stand и llm.
"""
import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app
from src.app.dependencies import get_chat_service
from src.app.features.chat.classifier import parse_classification
from src.app.features.chat.service import ChatService
from src.app.lib.stand_client import StandClient
from src.app.main import create_app
from src.app.shared.guard import GuardError


def _events(response):
    return [json.loads(chunk[6:]) for chunk in response.text.split('\n\n') if chunk.startswith('data: ')]


def _client_with_service(profile=None, classification=None):
    repository = SimpleNamespace(
        profile=AsyncMock(return_value=profile or {'owner': {}}),
        kb_search=AsyncMock(return_value={'results': []}),
    )
    model = SimpleNamespace(available=classification is not None, complete_json=AsyncMock())
    classifier = SimpleNamespace(classify=AsyncMock(return_value=classification))
    service = ChatService(repository, model, authorization='Bearer test-session', classifier=classifier)
    application = create_app()
    application.dependency_overrides[get_chat_service] = lambda: service
    return TestClient(application), repository, classifier


def test_entrypoint_and_greeting_do_not_need_old_main_httpx():
    assert any(route.path == '/chat' for route in app.routes)
    client, repository, classifier = _client_with_service()
    with client:
        response = client.post('/chat', headers={'Authorization': 'Bearer test-session'},
                               json={'message': 'Здравствуйте'})
    events = _events(response)
    assert [event['type'] for event in events] == ['status', 'message']
    assert len(events[-1]['buttons']) == 3
    repository.profile.assert_not_awaited()
    classifier.classify.assert_not_awaited()


def test_off_topic_uses_mock_classifier_without_stand():
    result = {'topic': 'off_topic', 'intent': None, 'confidence': 1.0}
    client, repository, classifier = _client_with_service(classification=result)
    with client:
        response = client.post('/chat', headers={'Authorization': 'Bearer test-session'},
                               json={'message': 'Посоветуй фильм'})
    events = _events(response)
    assert [event['type'] for event in events] == ['status', 'message']
    assert 'услугами Мотива' in events[-1]['text']
    repository.profile.assert_not_awaited()
    classifier.classify.assert_awaited_once()


def test_numbered_intent_reaches_account_card():
    classification = parse_classification({'scope': 'motiv', 'intent_id': 15, 'confidence': 1})
    profile = {'owner': {}, 'billing': {'balance': [{'sum': '100.50'}]}, 'roaming': {}}
    client, repository, classifier = _client_with_service(profile=profile, classification=classification)
    with client:
        response = client.post('/chat', headers={'Authorization': 'Bearer test-session'},
                               json={'message': 'Баланс'})
    event = _events(response)[-1]
    assert event['type'] == 'card'
    assert {'label': 'Баланс', 'value': '100,50 ₽'} in event['rows']
    repository.profile.assert_awaited_once()
    classifier.classify.assert_awaited_once()


def test_mistaken_payment_is_handed_to_operator():
    client, repository, classifier = _client_with_service(profile={'owner': {'region': {'name': 'Урал'}}})
    with client:
        response = client.post('/chat', headers={'Authorization': 'Bearer test-session'},
                               json={'message': 'Верните ошибочный платёж'})
    event = _events(response)[-1]
    assert event['type'] == 'handoff'
    assert 'ошибочного платежа' in event['summary'] and 'Урал' in event['summary']
    repository.profile.assert_awaited_once()
    classifier.classify.assert_not_awaited()


def test_forbidden_service_call_is_blocked_before_network():
    calls = []
    stand = StandClient('Bearer test-session', 'https://stand.example',
                        transport=httpx.MockTransport(lambda request: calls.append(request)))
    with pytest.raises(GuardError):
        asyncio.run(stand._request('POST', '/services/check',
                                   json={'service_id': 1740, 'action': 'activate'}))
    assert not calls


def test_foreign_number_is_rejected_before_profile_or_model():
    payload = base64.urlsafe_b64encode(b'{"subscriber_number":"79000000001"}').decode().rstrip('=')
    token = f'Bearer header.{payload}.signature'
    with TestClient(create_app()) as client:
        response = client.post('/chat', headers={'Authorization': token},
                               json={'message': 'Какой баланс у +7 (900) 000-00-02?'})
    assert _events(response) == [{'type': 'error', 'text': 'Я могу проверить данные только по номеру текущей сессии.'}]
