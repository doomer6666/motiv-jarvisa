"""Извлечение цитат из реплики. Значения не считаются данными биллинга."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TypedDict

from src.app.lib.llm_client import LLMClient
from src.app.shared.guard import redact_numbers

EXTRACTION_PROMPT = Path(__file__).with_name('extraction_prompt.txt').read_text(encoding='utf-8')
_FIELDS = ('amount', 'date', 'service')
_AMOUNT = re.compile(r'[+−-]?[0-9]+(?:[ \u00a0][0-9]{3})*(?:[.,][0-9]{1,2})?(?:\s*(?:₽|руб\w*\.?|р\.?))?', re.I)
_DATE = re.compile(
    r'(?:поза)?вчера|сегодня|завтра|на прошлой неделе|[0-9]{1,2}\.[0-9]{1,2}(?:\.[0-9]{2,4})?'
    r'|[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|'
    r'августа|сентября|октября|ноября|декабря)(?:\s+[0-9]{4})?', re.I,
)


class ExtractedFields(TypedDict):
    amount: str | None
    date: str | None
    service: str | None


def parse_fields(result: dict, message: str) -> ExtractedFields:
    if result.keys() != set(_FIELDS):
        raise ValueError('Ожидались amount, date, service')
    for value in result.values():
        if value is None:
            continue
        if (not isinstance(value, str) or not 1 <= len(value) <= 120 or value != value.strip()
                or any(ord(char) < 32 for char in value) or '[номер телефона]' in value
                or not re.search(rf'(?<!\w){re.escape(value)}(?!\w)', message)):
            raise ValueError('Значение поля должно присутствовать в реплике целиком')
    amount, date, service = (result[key] for key in _FIELDS)
    if amount is not None and not _AMOUNT.fullmatch(amount):
        raise ValueError('Неверный формат суммы')
    if date is not None and not _DATE.fullmatch(date):
        raise ValueError('Неверный формат даты')
    if service is not None and not any(char.isalpha() for char in service):
        raise ValueError('Нужно название услуги')
    if amount is not None and amount[-1].isdigit():
        # Не принимаем число из даты или объём тарифа за сумму.
        without_dates = re.sub(rf'(?<!\w)(?:{_DATE.pattern})(?!\w)', ' ', message, flags=re.I)
        if not re.search(rf'(?<![\w.,]){re.escape(amount)}(?!\w|[.,][0-9]|\s*(?:гб|гига\w*|минут\w*|смс)\b)',
                         without_dates, re.I):
            raise ValueError('Сумма неоднозначна')
    return {'amount': amount, 'date': date, 'service': service}


async def extract_fields(model: LLMClient, message: str) -> ExtractedFields:
    safe = redact_numbers(message)
    messages = [
        {'role': 'system', 'content': EXTRACTION_PROMPT},
        {'role': 'user', 'content': json.dumps({'message': safe}, ensure_ascii=False)},
    ]
    return await model.complete_json(messages, lambda result: parse_fields(result, safe), max_tokens=160)
