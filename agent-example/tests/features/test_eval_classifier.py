"""Оценка классификатора из main тестируется моками, без запросов к модели."""
import asyncio
import json

from eval_classifier import build_examples, evaluate
from src.app.lib.llm_client import LLMError


class PerfectClassifier:
    def __init__(self):
        self.calls = []
        self.answers = {
            (text, json.dumps(history, ensure_ascii=False)): {'topic': topic, 'intent': intent, 'confidence': 1.0}
            for text, history, topic, intent in build_examples()
        }

    async def classify(self, text, history):
        self.calls.append((text, history))
        return self.answers[(text, json.dumps(history, ensure_ascii=False))]


def test_evaluation_macro_f1_and_resume_from_checkpoint(tmp_path, capsys):
    checkpoint = tmp_path / 'classification.jsonl'
    model = PerfectClassifier()
    assert asyncio.run(evaluate(checkpoint, model)) == 0
    assert len(model.calls) == len(build_examples())
    assert len(checkpoint.read_text().splitlines()) == len(build_examples())
    output = capsys.readouterr().out
    assert 'Intent Macro-F1: 1.000' in output and 'Topic accuracy: 1.000' in output

    model.calls.clear()
    assert asyncio.run(evaluate(checkpoint, model)) == 0
    assert not model.calls


def test_evaluation_stops_cleanly_on_model_failure(capsys):
    class FailedClassifier:
        async def classify(self, text, history):
            raise LLMError('Модель недоступна')

    assert asyncio.run(evaluate(None, FailedClassifier())) == 2
    assert 'Замер прерван' in capsys.readouterr().out
