"""Сквозное объединение функционала main и существующих бизнес-правил."""
import json

import httpx
from fastapi import Header
from fastapi.testclient import TestClient

from src.app.dependencies import get_chat_service
from src.app.features.chat.repository import SubscriberRepository
from src.app.features.chat.service import ChatService
from src.app.lib.llm_client import LLMClient
from src.app.lib.stand_client import StandClient
from src.app.main import create_app


def result_json(scope, intent_id, confidence=0.9):
    content = json.dumps({'scope': scope, 'intent_id': intent_id, 'confidence': confidence})
    return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]})


def read_events(response):
    return [json.loads(chunk[6:]) for chunk in response.text.split('\n\n') if chunk.startswith('data: ')]


def client_with_mock_responses(stand, model):
    app = create_app()

    def dependency(authorization: str | None = Header(None)):
        client = StandClient(authorization or '', 'https://stand.example', transport=httpx.MockTransport(stand))
        llm = LLMClient('https://model.example/v1', 'key', 'model', transport=httpx.MockTransport(model))
        return ChatService(SubscriberRepository(client), llm, authorization=authorization)

    app.dependency_overrides[get_chat_service] = dependency
    return TestClient(app)


def test_real_classifier_plus_service_button_never_changes_service(profiles):
    profile = profiles['9000000004']
    profile['available_services'][0].update(price_rub='230', period='разово', conditions='Условия пакета.')
    calls = []

    def stand(request):
        calls.append(request)
        assert request.method == 'GET' and request.url.path == '/profile'
        return httpx.Response(200, json=profile)

    def model(request):
        assert json.loads(request.content)['max_tokens'] == 160
        return result_json('motiv', 14)

    with client_with_mock_responses(stand, model) as client:
        response = client.post('/chat', headers={'Authorization': 'Bearer unchanged'},
                               json={'message': 'Подключите ещё 3 ГБ'})
    event = read_events(response)[-1]
    assert event['buttons'][0]['kind'] == 'service'
    assert event['buttons'][0]['service_id'] == 1740
    assert event['buttons'][0]['action'] == 'activate'
    assert '230,00 ₽' in event['text'] and 'Условия пакета' in event['text']
    assert len(calls) == 1 and calls[0].headers['Authorization'] == 'Bearer unchanged'
    # /services/check и /services/confirm не вызываются агентом.
    assert all('/services/' not in call.url.path for call in calls)


def test_real_classifier_off_topic_does_not_query_stand_or_handoff():
    calls = []

    def stand(request):
        calls.append(request)
        raise AssertionError('Посторонний вопрос не должен читать профиль')

    with client_with_mock_responses(stand, lambda request: result_json('off_topic', 0)) as client:
        response = client.post('/chat', headers={'Authorization': 'Bearer unchanged'},
                               json={'message': 'Посоветуй фильм'})
    events = read_events(response)
    assert [event['type'] for event in events] == ['status', 'message']
    assert 'услугами Мотива' in events[-1]['text']
    assert not calls


def test_invalid_classifier_response_retries_then_uses_diagnosis(profiles):
    stand_calls, model_calls = [], []

    def stand(request):
        stand_calls.append(request)
        return httpx.Response(200, json=profiles['9000000003'])

    def model(request):
        model_calls.append(request)
        return result_json('unclear', 15)  # неверная пара scope / intent_id

    with client_with_mock_responses(stand, model) as client:
        response = client.post('/chat', headers={'Authorization': 'Bearer unchanged'},
                               json={'message': 'Не работает интернет'})
    assert len(model_calls) == 2
    assert len(stand_calls) == 1 and stand_calls[0].url.path == '/profile'
    event = read_events(response)[-1]
    assert event['type'] == 'message' and '193,01 ₽' in event['text']
    assert event['buttons'][0]['amount'] == 193.01
