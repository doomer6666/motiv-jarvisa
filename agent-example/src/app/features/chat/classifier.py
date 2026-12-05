"""Классификация тематики и 15 намерений с проверкой JSON модели."""
from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

from src.app.lib.llm_client import LLMClient
from src.app.shared.guard import redact_numbers

# Порядок соответствует нумерации в intent_prompt.txt.
INTENTS = {
    'internet_not_working': 'Интернет не работает',
    'get_tariff': 'Узнать тариф',
    'no_signal': 'Нет связи',
    'dispute_charge': 'Оспорить списание',
    'payment_not_received': 'Платёж не зачислился',
    'block_or_unblock_number': 'Блокировка и разблокировка номера',
    'slow_internet': 'Медленный интернет',
    'change_tariff': 'Сменить тариф',
    'deactivate_service': 'Отключить услугу',
    'roaming': 'Роуминг',
    'modem_settings': 'Настройки и режим модема',
    'subscription_fee_date': 'Дата списания абонплаты',
    'data_limit': 'Ограничение, исчерпан пакет',
    'activate_service': 'Подключить услугу или пакет',
    'get_balance': 'Проверить баланс',
}
CLASSIFY_PROMPT = Path(__file__).with_name('intent_prompt.txt').read_text(encoding='utf-8')
_INTENT_BY_ID = (None, *INTENTS)


class Classification(TypedDict):
    topic: str
    intent: str | None
    confidence: float


def parse_classification(data: dict) -> Classification:
    if data.keys() != {'scope', 'intent_id', 'confidence'}:
        raise ValueError('Ожидались scope, intent_id и confidence')
    scope, intent_id, confidence = data['scope'], data['intent_id'], data['confidence']
    if scope not in ('motiv', 'off_topic', 'unclear'):
        raise ValueError('Неизвестная тематика')
    if type(intent_id) is not int or not 0 <= intent_id < len(_INTENT_BY_ID):
        raise ValueError('Недопустимое намерение')
    if scope != 'motiv' and intent_id != 0:
        raise ValueError('Намерение не соответствует тематике')
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        raise ValueError('Недопустимая уверенность')
    return {'topic': 'on_topic' if scope == 'motiv' else scope,
            'intent': _INTENT_BY_ID[intent_id], 'confidence': float(confidence)}


class IntentClassifier:
    def __init__(self, model: LLMClient):
        self.model = model

    async def classify(self, text: str, history: list[dict]) -> Classification:
        clean_history = [
            {'role': item['role'], 'content': redact_numbers(item['content'])}
            for item in history
            if item.get('role') in ('user', 'assistant') and isinstance(item.get('content'), str)
        ]
        messages = [
            {'role': 'system', 'content': CLASSIFY_PROMPT},
            {'role': 'user', 'content': json.dumps(
                {'message': redact_numbers(text), 'history': clean_history}, ensure_ascii=False)},
        ]
        return await self.model.complete_json(messages, parse_classification, max_tokens=160)
