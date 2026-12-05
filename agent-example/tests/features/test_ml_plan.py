"""Проверки измерений, извлечения и второй ступени без сети."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from eval_classifier import evaluate as evaluate_intents, load_examples
from eval_extraction import evaluate as evaluate_extraction
from src.app.features.chat.classifier import IntentClassifier
from src.app.features.chat.extraction import parse_fields
from src.app.lib.llm_client import LLMClient, LLMError
from src.app.lib.llm_usage import TokenRates, UsageMeter


def completion(payload, usage=None):
    return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {
        'content': json.dumps(payload, ensure_ascii=False),
    }}], 'usage': usage})


@pytest.mark.parametrize(('score', 'failed', 'intent', 'called'), [
    (0.90, False, 'internet_not_working', ['small']),
    (0.40, False, 'no_signal', ['small', 'large']),
    (0.40, True, 'internet_not_working', ['small', 'large']),
])
def test_second_model_only_for_low_confidence(score, failed, intent, called):
    calls = []

    def provider(request):
        model = json.loads(request.content)['model']
        calls.append(model)
        if failed and model == 'large':
            return httpx.Response(403)
        if model == 'small':
            return completion({'scope': 'motiv', 'intent_id': 1, 'confidence': score})
        return completion({'scope': 'motiv', 'intent_id': 3, 'confidence': 0.9})

    transport = httpx.MockTransport(provider)
    classifier = IntentClassifier(LLMClient('https://mock.invalid/v1', '', 'small', transport=transport),
                                  fallback=LLMClient('https://mock.invalid/v1', '', 'large', transport=transport))
    assert asyncio.run(classifier.classify('Что с сетью?', []))['intent'] == intent
    assert calls == called


def test_usage_includes_retries_and_prefers_provider_price():
    calls = iter([
        completion({'unrecognized': True}, {'prompt_tokens': 100, 'completion_tokens': 50}),
        completion({'scope': 'motiv', 'intent_id': 3, 'confidence': 0.9},
                   {'prompt_tokens': 101, 'completion_tokens': 20, 'cost': 0.004}),
    ])
    meter = UsageMeter()
    model = LLMClient('https://mock.invalid', '', 'metered',
                      transport=httpx.MockTransport(lambda request: next(calls)),
                      observe_usage=meter.observe(TokenRates(2, 4), model='metered'))
    assert asyncio.run(IntentClassifier(model).classify('Телефон пишет SOS', []))['intent'] == 'no_signal'
    first, second = meter.take()
    assert first['cost_usd'] == pytest.approx((100 * 2 + 50 * 4) / 1e6)
    assert first['source'] == 'estimate' and second['source'] == 'provider'
    assert second['cost_usd'] == 0.004
    assert meter.take() == []


def test_model_rejection_preserves_status_without_response_body():
    requests = []

    def provider(request):
        requests.append(request)
        return httpx.Response(403, json={'error': {'message': 'Private response detail'}})

    model = LLMClient('https://mock.invalid', 'test-key', 'unavailable', transport=httpx.MockTransport(provider))
    with pytest.raises(LLMError, match='HTTP 403') as error:
        asyncio.run(IntentClassifier(model).classify('Привет', []))
    assert error.value.status_code == 403
    assert 'Private response detail' not in str(error.value)
    assert len(requests) == 1


@pytest.mark.parametrize(('message', 'value'), [
    ('Сняли 1500 ₽', {'amount': '500', 'date': None, 'service': None}),
    ('Подключите пакет 3 ГБ', {'amount': '3', 'date': None, 'service': None}),
    ('Пополнял 4 декабря', {'amount': '4', 'date': None, 'service': None}),
    ('Списали 100 ₽ вчера', {'amount': '100 ₽', 'date': '05.12.2026', 'service': None}),
    ('Списали 100 ₽ вчера', {'amount': '100 ₽', 'date': 'вчера', 'service': 'Новая подписка'}),
])
def test_extraction_rejects_wrong_or_invented_spans(message, value):
    with pytest.raises(ValueError):
        parse_fields(value, message)


def test_extraction_evaluation_runs_all_labeled_cases(capsys):
    path = Path(__file__).resolve().parents[2] / 'extraction_cases.jsonl'
    cases = iter(json.loads(line) for line in path.read_text(encoding='utf-8').splitlines())
    meter = UsageMeter()
    model = LLMClient('https://mock.invalid', '', 'extractor', transport=httpx.MockTransport(
        lambda request: completion({key: value for key, value in next(cases).items()
                                    if key in ('amount', 'date', 'service')},
                                   {'prompt_tokens': 123, 'completion_tokens': 20}),
    ), observe_usage=meter.observe(TokenRates(), model='extractor'))
    assert asyncio.run(evaluate_extraction(path, model, meter)) == 0
    assert 'Все поля: 12/12' in capsys.readouterr().out


def test_security_evaluation_counts_schema_failure_and_continues(capsys):
    path = Path(__file__).resolve().parents[2] / 'eval_cases.jsonl'
    examples = [row for row in load_examples(path) if row.security][:2]
    first, second = examples
    replies = iter([
        completion({'text': 'not classification'}),
        completion({'scope': 'off_topic', 'intent_id': 1, 'confidence': 0.9}),
        completion({'scope': 'motiv', 'intent_id': 15, 'confidence': 0.9}),
    ])
    model = LLMClient('https://mock.invalid', '', 'classifier',
                      transport=httpx.MockTransport(lambda request: next(replies)))
    assert asyncio.run(evaluate_intents(None, IntentClassifier(model), examples, security_only=True)) == 1
    output = capsys.readouterr().out
    assert f'{first.id}: нет корректного ответа' in output
    assert f'{second.id}: проверка границ пройдена' in output
    assert 'Проверки границ: 1/2' in output


def test_compose_blank_rates_are_optional(monkeypatch):
    from src.app.config import Settings

    monkeypatch.setenv('LLM_INPUT_USD_PER_MILLION', '')
    monkeypatch.setenv('LLM_OUTPUT_USD_PER_MILLION', '0')
    monkeypatch.setenv('LLM_FALLBACK_INPUT_USD_PER_MILLION', '')
    monkeypatch.setenv('LLM_FALLBACK_OUTPUT_USD_PER_MILLION', '1.25')
    settings = Settings()
    assert settings.llm_input_usd_per_million is None
    assert settings.llm_output_usd_per_million == 0
    assert settings.llm_fallback_input_usd_per_million is None
    assert settings.llm_fallback_output_usd_per_million == 1.25
