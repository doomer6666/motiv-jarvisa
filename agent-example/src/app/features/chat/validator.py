"""Консервативная проверка текста модели перед отправкой абоненту.

Проверка цифр сверяет целые числа, десятичные значения и даты целиком, а не
подстроки. Числительные словами и неоднозначные выражения отвергаются: это
безопаснее, чем ошибочно признать их подтверждёнными. Проверка не доказывает
семантическую правильность текста; диагностика поэтому остаётся шаблонной.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

MIN_LENGTH = 12
MAX_LENGTH = 1200

# Унифицированные и совместимые иероглифы, включая дополнительные плоскости.
_HAN = re.compile(r'[\u2e80-\u2fdf\u3007\u3100-\u312f\u31a0-\u31ef'
                  r'\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]')
_NUMERIC = re.compile(
    r'(?P<date>(?<![0-9])(?:[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})(?![0-9]))'
    r'|(?P<scientific>(?<![0-9])[-+−]?[0-9]+(?:[.,][0-9]+)?[eE][+-]?[0-9]+(?![0-9]))'
    r'|(?P<number>(?<![0-9])[-+−]?(?:[0-9]{1,3}(?:\s[0-9]{3})+|[0-9]+)(?:[.,][0-9]+)?(?![0-9]))'
)
# Числительные словами в ответах не принимаем без полноценного семантического
# разбора. Просим модель использовать цифры, а иначе возвращаем запасной ответ.
_NUMBER_WORDS = re.compile(
    r'\b(?:нол\w*|нул\w*|один|одна|одно|одну|одной|одного|одному|одним|'
    r'два|две|двух|двум|двумя|три|трёх|трех|трём|трем|тремя|'
    r'четыр\w*|пять|пят[ьиью]\w*|шест\w*|семь|сем[ьиью]\w*|восемь|восьм\w*|'
    r'девять|девят\w*|десять|десят\w*|одиннадцат\w*|двенадцат\w*|'
    r'тринадцат\w*|четырнадцат\w*|пятнадцат\w*|шестнадцат\w*|'
    r'семнадцат\w*|восемнадцат\w*|девятнадцат\w*|двадцат\w*|тридцат\w*|'
    r'сорок\w*|пятьдесят|пятидесят\w*|шестьдесят|шестидесят\w*|'
    r'семьдесят|семидесят\w*|восемьдесят|восьмидесят\w*|девяност\w*|'
    r'сто|ста|сотн\w*|двести|двухсот\w*|триста|трёхсот\w*|трехсот\w*|'
    r'четыреста|четырёхсот\w*|четырехсот\w*|пятьсот|шестьсот|семьсот|'
    r'восемьсот|девятьсот|тысяч\w*|миллион\w*|миллиард\w*|'
    r'полтора|полторы|половин\w*|перв\w*|втор\w*|трет\w*|четв[её]рт\w*|'
    r'пят[ыо]\w*|седьм\w*|'
    r'zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
    r'first|second|third|fourth|hundred|thousand)\b',
    re.IGNORECASE,
)
_UNFINISHED_WORD = re.compile(
    r'(?:^|\s)(?:и|или|но|что|если|для|на|по|при|в|с|к|из|до|от|об|за|не|а|то)\s*[.!?]$',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    reason: str = ''


def _values(value: Any) -> Iterable[Any]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _values(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _values(item)
    elif isinstance(value, (str, int, float, Decimal)) and not isinstance(value, bool):
        yield value


def _number_tokens(text: str) -> tuple[set[tuple[str, Any]], bool]:
    # Разделённый пробелом знак всё равно относится к числу: − 10 != 10.
    text = re.sub(r'(?<![0-9])([-+−])\s+(?=[0-9])', r'\1', text)
    tokens: set[tuple[str, Any]] = set()
    for match in _NUMERIC.finditer(text):
        if match.group('date'):
            raw = match.group('date')
            try:
                if '.' in raw:
                    day, month, year = map(int, raw.split('.'))
                    day_value = date(year, month, day)
                else:
                    day_value = date.fromisoformat(raw)
                tokens.add(('date', day_value.isoformat()))
            except ValueError:
                return set(), False
        else:
            raw = re.sub(r'\s', '', match.group('scientific') or match.group('number'))
            raw = raw.replace('−', '-').replace(',', '.')
            try:
                value = Decimal(raw)
            except InvalidOperation:
                return set(), False
            if not value.is_finite():
                return set(), False
            tokens.add(('number', value))
    return tokens, True


def fact_number_tokens(facts: Any) -> set[tuple[str, Any]]:
    result: set[tuple[str, Any]] = set()
    for value in _values(facts):
        if isinstance(value, (int, float, Decimal)):
            try:
                numeric = Decimal(str(value))
            except InvalidOperation:
                continue
            if numeric.is_finite():
                result.add(('number', numeric))
            continue
        tokens, valid = _number_tokens(str(value))
        if valid:
            result.update(tokens)
    return result


def _balanced(text: str) -> bool:
    stack: list[str] = []
    closing = {')': '(', ']': '[', '}': '{', '»': '«', '”': '“'}
    for char in text:
        if char in ('(', '[', '{', '«', '“'):
            stack.append(char)
        elif char in closing:
            if not stack or stack.pop() != closing[char]:
                return False
    return not stack and text.count('**') % 2 == 0 and text.count('`') % 2 == 0


def validate_model_text(text: Any, facts: Any, *, min_length: int = MIN_LENGTH,
                        max_length: int = MAX_LENGTH) -> ValidationResult:
    if not isinstance(text, str):
        return ValidationResult(False, 'not_text')
    text = text.strip()
    if not min_length <= len(text) <= max_length:
        return ValidationResult(False, 'length')
    if _HAN.search(text):
        return ValidationResult(False, 'han_characters')
    if re.search(r'[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]', text):
        return ValidationResult(False, 'hidden_characters')
    if re.search(r'</?think\b|<\|[^>]+\|>', text, re.IGNORECASE):
        return ValidationResult(False, 'internal_markup')
    if any(char.isdigit() and char not in '0123456789' for char in text):
        return ValidationResult(False, 'unsupported_digits')
    if (_NUMBER_WORDS.search(text) or re.search(r'[\u2160-\u2188]', text)
            or re.search(r'(?<![A-Za-z0-9])[IVXLCDM]{1,8}(?![A-Za-z0-9])', text)):
        return ValidationResult(False, 'number_words')
    # Дроби, масштабирующие суффиксы и научную запись не пытаемся
    # интерпретировать как отдельные цифры.
    if (re.search(r'[0-9]\s*[/×*]\s*[0-9]', text)
            or re.search(r'[0-9](?:[eE]|[.,]{2,})[+-]?[0-9]', text)
            or re.search(r'[0-9]\s*(?:тыс\.?|млн\.?|млрд\.?|[kк])\b', text, re.IGNORECASE)):
        return ValidationResult(False, 'ambiguous_number')
    if not _balanced(text):
        return ValidationResult(False, 'unbalanced')
    ending = re.sub(r'[\s"\'»”\)\]\}*_`]+$', '', text)
    if (not ending or ending[-1] not in '.!?' or ending.endswith('...')
            or _UNFINISHED_WORD.search(ending)):
        return ValidationResult(False, 'unfinished')
    if re.search(r'(\S)\1{14,}', text) or re.search(r'\b(\w+)(?:\s+\1){3,}\b', text, re.IGNORECASE):
        return ValidationResult(False, 'repetition')
    output_numbers, valid_numbers = _number_tokens(text)
    if not valid_numbers:
        return ValidationResult(False, 'invalid_number')
    if not output_numbers.issubset(fact_number_tokens(facts)):
        return ValidationResult(False, 'unknown_number')
    return ValidationResult(True)


def model_event_or_fallback(text: Any, facts: Any, fallback: dict) -> dict:
    """Fallback — шаблон Diagnosis.event() либо событие handoff."""
    if validate_model_text(text, facts).valid:
        return {'type': 'message', 'text': text.strip()}
    return fallback
