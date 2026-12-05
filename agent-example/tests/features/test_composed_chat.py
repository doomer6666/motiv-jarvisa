"""Сквозная сборка роутера, сервиса, репозитория и клиентов с HTTP-моками."""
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


def events(response):
    return [json.loads(chunk[6:]) for chunk in response.text.split('\n\n') if chunk.startswith('data: ')]


def client_with_mocks(stand, model):
    app = create_app()

    def wired_service(authorization: str = Header(...)):
        repository = SubscriberRepository(StandClient(authorization, 'https://stand.example',
                                                       transport=httpx.MockTransport(stand)))
        llm = LLMClient('https://model.example/v1', '', 'mock', transport=httpx.MockTransport(model))
        return ChatService(repository, llm, authorization=authorization)

    app.dependency_overrides[get_chat_service] = wired_service
    return TestClient(app)


def test_full_internet_flow_uses_model_only_for_classification(profiles):
    calls, model_calls = [], []

    def stand(request):
        calls.append(request)
        assert request.method == 'GET' and request.url.path == '/profile'
        return httpx.Response(200, json=profiles['9000000003'])

    def model(request):
        model_calls.append(request)
        assert json.loads(request.content)['max_tokens'] == 160
        result = json.dumps({'scope': 'motiv', 'intent_id': 1, 'confidence': 0.95})
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'stop', 'message': {'content': result}},
        ]})

    with client_with_mocks(stand, model) as client:
        response = client.post('/chat', headers={'Authorization': 'Bearer unchanged'},
                               json={'message': 'Не работает интернет'})
    assert calls[0].headers['Authorization'] == 'Bearer unchanged'
    assert len(calls) == 1 and len(model_calls) == 1
    answer = events(response)[-1]
    assert '193,01 ₽' in answer['text']
    assert answer['buttons'][0]['kind'] == 'topup' and answer['buttons'][0]['amount'] == 193.01


def test_full_general_flow_rejects_mocked_model_hallucination(profiles):
    stand_calls, model_calls = [], []

    def stand(request):
        stand_calls.append(request)
        if request.url.path == '/profile':
            return httpx.Response(200, json=profiles['9000000008'])
        assert request.url.path == '/kb/search'
        return httpx.Response(200, json={'results': [{'title': 'Цена', 'text': 'Стоимость — 313 ₽.'}]})

    def model(request):
        model_calls.append(request)
        payload = json.loads(request.content)
        result = ({'scope': 'motiv', 'intent_id': 10, 'confidence': 0.9}
                  if payload['max_tokens'] == 160 else {'text': 'Стоимость — 318 ₽.'})
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'stop', 'message': {'content': json.dumps(result, ensure_ascii=False)}},
        ]})

    with client_with_mocks(stand, model) as client:
        response = client.post('/chat', headers={'Authorization': 'Bearer unchanged'},
                               json={'message': 'Какая плата за опцию?'})
    assert [request.url.path for request in stand_calls] == ['/profile', '/kb/search']
    assert all(request.headers['Authorization'] == 'Bearer unchanged' for request in stand_calls)
    assert len(model_calls) == 3  # классификация и две попытки безопасной формулировки
    assert events(response)[-1]['buttons'][0]['label'] == 'Условия роуминга МОТИВа'
    assert all(event['type'] != 'handoff' for event in events(response))
    assert '318 ₽' not in response.text
