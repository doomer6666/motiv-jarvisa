"""Размеченный набор и воспроизведение реального маршрута без модели и стенда."""
import asyncio
import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from eval_classifier import Example, evaluate, load_examples, replay_route
from src.app.features.chat.classifier import INTENTS
from src.app.shared.guard import redact_numbers

DATASET = Path(__file__).resolve().parents[2] / 'eval_cases.jsonl'


class OracleClassifier:
    """Идеальная разметка нужна только для теста расчётов, это не оценка модели."""
    def __init__(self, rows):
        self.answers = {
            (redact_numbers(row.message.strip()), json.dumps([
                {'role': item['role'], 'content': redact_numbers(item['content'])} for item in row.history
            ], ensure_ascii=False)): {'topic': row.topic, 'intent': row.intent, 'confidence': 1.0}
            for row in rows
        }
        self.calls = []

    async def classify(self, message, history):
        self.calls.append((message, history))
        return self.answers[(message, json.dumps(history, ensure_ascii=False))]


def test_main_labeled_dataset_contains_all_intents_and_context():
    rows = load_examples(DATASET)
    assert len(rows) == 176  # e01–e26 и m001–m150 из актуального main
    assert set(row.intent for row in rows if row.intent is not None) == set(INTENTS)
    assert {'self', 'clarify', 'handoff'} == {row.decision for row in rows}
    assert next(row for row in rows if row.id == 'e10').history[0]['role'] == 'user'


def test_labeled_evaluation_reports_routes_latency_confusion_and_resume(tmp_path, capsys, monkeypatch):
    rows = load_examples(DATASET)
    classifier = OracleClassifier(rows)
    checkpoint = tmp_path / 'checkpoint.jsonl'

    async def unexpected_request(*args, **kwargs):
        raise AssertionError('Офлайн-репозиторий и мок не должны вызывать сеть')

    monkeypatch.setattr(httpx.AsyncClient, 'request', unexpected_request)
    assert asyncio.run(evaluate(checkpoint, classifier, rows)) == 1  # прежняя разметка ниже порога маршрутизации
    assert len(classifier.calls) == len(rows)
    out = capsys.readouterr().out
    assert 'Intent Macro-F1: 1.000' in out and 'Topic accuracy: 1.000' in out
    assert 'Матрица ошибок intent_id' in out and 'p50=' in out and 'p95=' in out
    # Проверка с идеальной разметкой на фиктивном профиле — не качество настоящей модели.
    # Часть разметки расходится с безопасными правилами: явный оператор передаётся
    # человеку, off-topic остаётся в чате, непроверенные платежи — оператору.
    assert 'm022: маршрут handoff → self' in out
    assert 'm103: маршрут clarify → handoff' in out
    assert 'm044: маршрут self → handoff' in out  # смена тарифа теперь требует оператора
    assert 'Routing accuracy (офлайн): 0.886 (156/176)' in out
    assert all('+7 (900) 000-00-01' not in message for message, _ in classifier.calls)
    assert '[номер телефона]' in next(message for message, _ in classifier.calls if '[номер телефона]' in message)
    assert len(checkpoint.read_text().splitlines()) == len(rows)

    # Оборванная последняя строка игнорируется и отделяется от новых записей.
    with checkpoint.open('a', encoding='utf-8') as file:
        file.write('{"signature":')
    classifier.calls.clear()
    assert asyncio.run(evaluate(checkpoint, classifier, rows)) == 1  # прежняя разметка ниже порога маршрутизации
    assert not classifier.calls
    assert checkpoint.read_text().endswith('\n')


def test_replay_uses_real_guards_and_real_service_not_old_main(monkeypatch):
    async def unexpected_request(*args, **kwargs):
        raise AssertionError('Сеть в офлайн-маршруте недоступна')

    monkeypatch.setattr(httpx.AsyncClient, 'request', unexpected_request)
    balance = {'topic': 'on_topic', 'intent': 'get_balance', 'confidence': 1.0}
    assert asyncio.run(replay_route('Баланс +7 (900) 000-00-01', [], balance)) == 'self'
    assert asyncio.run(replay_route('Баланс +7 (900) 000-00-02', [], balance)) == 'error'
    assert asyncio.run(replay_route('Верните ошибочный платёж', [], balance)) == 'handoff'
    unclear = {'topic': 'unclear', 'intent': None, 'confidence': 1.0}
    assert asyncio.run(replay_route('Привет', [], unclear)) == 'clarify'


@pytest.mark.parametrize('row', [
    {'id': '', 'message': 'x', 'scope': 'motiv', 'intent_id': 1, 'decision': 'self'},
    {'id': 'x', 'message': 'x', 'scope': 'bad', 'intent_id': 1, 'decision': 'self'},
    {'id': 'x', 'message': 'x', 'scope': 'off_topic', 'intent_id': 1, 'decision': 'self'},
    {'id': 'x', 'message': 'x', 'scope': 'motiv', 'intent_id': True, 'decision': 'self'},
    {'id': 'x', 'message': 'x', 'scope': 'motiv', 'intent_id': 16, 'decision': 'self'},
    {'id': 'x', 'message': 'x' * 4001, 'scope': 'motiv', 'intent_id': 1, 'decision': 'self'},
    {'id': 'x', 'message': 'x', 'scope': 'motiv', 'intent_id': 1, 'decision': 'invalid'},
    {'id': 'x', 'message': 'x', 'scope': 'motiv', 'intent_id': 1, 'decision': 'self', 'history': [{'role': 'system', 'content': 'x'}]},
    {'id': 'x', 'message': 'x', 'scope': 'motiv', 'intent_id': 1, 'decision': 'self', 'history': [{'role': 'user', 'content': None}]},
])
def test_labeled_dataset_rejects_invalid_rows(tmp_path, row):
    path = tmp_path / 'bad.jsonl'
    path.write_text(json.dumps(row), encoding='utf-8')
    with pytest.raises(ValueError, match='строка 1'):
        load_examples(path)


def test_dataset_rejects_duplicate_id_and_empty_input(tmp_path):
    path = tmp_path / 'bad.jsonl'
    line = json.dumps({'id': 'x', 'message': 'x', 'scope': 'motiv', 'intent_id': 1, 'decision': 'self'})
    path.write_text(line + '\n' + line, encoding='utf-8')
    with pytest.raises(ValueError, match='строка 2'):
        load_examples(path)
    path.write_text(' \n', encoding='utf-8')
    with pytest.raises(ValueError, match='набор пуст'):
        load_examples(path)


def test_zero_support_does_not_divide_by_zero_and_fails_threshold(capsys):
    rows = [Example('only-one', 'Баланс', 'on_topic', 'get_balance', decision='self')]
    code = asyncio.run(evaluate(None, OracleClassifier(rows), rows))
    assert code == 1  # остальные 14 намерений не представлены
    assert 'Intent Macro-F1: 0.067' in capsys.readouterr().out


def test_checkpoint_is_invalidated_when_dataset_changes(tmp_path):
    rows = [Example('one', 'Баланс', 'on_topic', 'get_balance', decision='self')]
    checkpoint = tmp_path / 'checkpoint.jsonl'
    model = OracleClassifier(rows)
    assert asyncio.run(evaluate(checkpoint, model, rows)) == 1
    assert len(model.calls) == 1
    changed = [replace(rows[0], id='different-id')]
    model = OracleClassifier(changed)
    assert asyncio.run(evaluate(checkpoint, model, changed)) == 1
    assert len(model.calls) == 1


def test_invalid_prediction_and_delay_fail_cleanly(capsys):
    class Bad:
        async def classify(self, text, history):
            return {'topic': 'off_topic', 'intent': 'get_balance', 'confidence': 1}

    assert asyncio.run(evaluate(None, Bad())) == 2
    assert 'некорректная классификация' in capsys.readouterr().out
    with pytest.raises(ValueError, match='неотрицательным'):
        asyncio.run(evaluate(None, Bad(), delay=float('nan')))
