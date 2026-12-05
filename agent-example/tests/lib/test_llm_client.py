import asyncio
import json

import httpx
import pytest

from src.app.lib.llm_client import LLMClient


def test_openai_compatible_request_and_mock_response():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'stop', 'message': {'content': 'Готовый ответ модели.'}},
        ]})

    client = LLMClient('https://model.example/v1', 'key', 'model', transport=httpx.MockTransport(handler))
    result = asyncio.run(client.complete([{'role': 'user', 'content': 'Вопрос'}]))
    assert result == 'Готовый ответ модели.'
    assert str(calls[0].url) == 'https://model.example/v1/chat/completions'
    assert calls[0].headers['Authorization'] == 'Bearer key'
    assert json.loads(calls[0].content)['model'] == 'model'


def test_openrouter_json_mode_disables_reasoning_and_uses_requested_limit():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}},
        ]})

    client = LLMClient('https://openrouter.ai/api/v1', 'key', 'model', transport=httpx.MockTransport(handler))
    result = asyncio.run(client.complete_json([], lambda data: data['ok'], max_tokens=160))
    assert result is True
    body = json.loads(calls[0].content)
    assert body['response_format'] == {'type': 'json_object'}
    assert body['reasoning'] == {'enabled': False}
    assert body['temperature'] == 0 and body['max_tokens'] == 160


def test_model_finish_reason_length_is_never_accepted():
    def handler(request):
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'length', 'message': {'content': 'Это ответ с точкой.'}},
        ]})

    client = LLMClient('https://model.example/v1', '', 'model', transport=httpx.MockTransport(handler))
    with pytest.raises(RuntimeError, match='не завершила'):
        asyncio.run(client.complete([{'role': 'user', 'content': 'Вопрос'}]))


def test_disabled_and_unavailable_model_have_safe_errors():
    with pytest.raises(RuntimeError, match='не настроена'):
        asyncio.run(LLMClient('', '', '').complete([]))
    transport = httpx.MockTransport(lambda request: httpx.Response(503, text='secret data'))
    client = LLMClient('https://model.example', '', 'model', transport=transport)
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(client.complete([]))
    assert 'secret' not in str(caught.value)
