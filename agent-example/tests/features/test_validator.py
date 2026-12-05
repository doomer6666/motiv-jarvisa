import pytest

from src.app.features.internet.service import diagnose_internet
from src.app.features.chat.validator import fact_number_tokens, model_event_or_fallback, validate_model_text


FACTS = {'fee': '313.00', 'balance': '-10.50', 'date': '2026-12-17',
         'pack': {'volume': 4.5, 'nominal': 10}, 'large_amount': '1 000,00'}


@pytest.mark.parametrize('text', [
    'Абонплата составляет 313 ₽. Баланс: -10,50 ₽.',
    'Списание запланировано на 17.12.2026. В пакете осталось 4,5 ГБ.',
    'Доступно 10 ГБ, сумма составляет 1000,00 ₽.',
])
def test_valid_text_and_localized_number_forms(text):
    assert validate_model_text(text, FACTS).valid


@pytest.mark.parametrize(('text', 'reason'), [
    ('Абонплата составляет 318 ₽.', 'unknown_number'),
    ('Абонплата составляет 31 ₽.', 'unknown_number'),  # не подстрока 313
    ('Баланс составляет 10,50 ₽.', 'unknown_number'),  # знак важен
    ('Списание ожидается 18.12.2026.', 'unknown_number'),
    ('Текст содержит 汉 символы.', 'han_characters'),
    ('Абонплата составляет 313 рубл', 'unfinished'),
    ('Интернет недоступен пото...', 'unfinished'),
    ('Интернет недоступен…', 'unfinished'),
    ('Проверьте (ваш баланс.', 'unbalanced'),
    ('Стоимость услуги составляет триста рублей.', 'number_words'),
    ('Баланс составляет ٣ рубля.', 'unsupported_digits'),
    ('Абонплата составляет 3\u200b13 рублей.', 'hidden_characters'),
    ('<think>Здесь рассуждение.</think> Ответ готов.', 'internal_markup'),
    ('Это четвёртый платёж по счёту.', 'number_words'),
    ('Это IV платёж по счёту.', 'number_words'),
    ('Сумма составляет 10/313 рублей.', 'ambiguous_number'),
    ('Сумма составляет 1e3 рублей.', 'ambiguous_number'),
    ('Сумма составляет 10 тыс. рублей.', 'ambiguous_number'),
    ('Слишком коротко', 'unfinished'),
    ('да да да да да да да да.', 'repetition'),
])
def test_reject_invalid_or_unsafe_text(text, reason):
    result = validate_model_text(text, FACTS)
    assert not result.valid
    assert result.reason == reason


def test_invalid_lengths_and_non_text():
    assert validate_model_text('ok.', FACTS).reason == 'length'
    assert validate_model_text('А' * 1201 + '.', FACTS).reason == 'length'
    assert validate_model_text(None, FACTS).reason == 'not_text'


def test_only_fact_values_not_keys_are_trusted():
    assert fact_number_tokens({'fake_318': '313'}) == {('number', 313)}
    assert not validate_model_text('Абонплата составляет 318 ₽.', {'fake_318': '313'}).valid


def test_scientific_facts_and_unusual_thousand_separator_are_not_split():
    from decimal import Decimal
    facts = {'large': Decimal('1E+20'), 'other': 0}
    assert fact_number_tokens(facts) == {('number', Decimal('1E+20')), ('number', Decimal(0))}
    assert not validate_model_text('Сумма составляет 1 рубль.', facts).valid
    assert not validate_model_text('Сумма составляет 1\u2009000 рублей.', {'one': 1, 'zero': 0}).valid


def test_no_fact_or_question_numbers_do_not_get_whitelisted():
    fallback = {'type': 'handoff', 'summary': 'Нужен оператор'}
    result = model_event_or_fallback('Абонплата составляет 318 ₽.', {'fee': '313'}, fallback)
    assert result is fallback


def test_invalid_model_uses_diagnosis_template(profiles):
    diagnosis = diagnose_internet(profiles['9000000003'])
    fallback = diagnosis.event()
    response = model_event_or_fallback('Абонплата составляет 318 ₽.', diagnosis.facts, fallback)
    assert response == fallback
    assert '193,01 ₽' in response['text']
    assert '318' not in response['text']


def test_valid_model_event(profiles):
    fallback = diagnose_internet(profiles['9000000003']).event()
    response = model_event_or_fallback('Абонплата составляет 313 ₽.', {'fee': 313}, fallback)
    assert response == {'type': 'message', 'text': 'Абонплата составляет 313 ₽.'}
