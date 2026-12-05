"""Тесты сервиса с моковым репозиторием и моковой моделью, без HTTP."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.app.features.chat.intents import classify
from src.app.features.chat.repository import SubscriberRepository
from src.app.lib.llm_client import LLMError
from src.app.shared.guard import GuardError, requested_phone_numbers
from src.app.features.chat.schemas import ChatRequest
from src.app.features.chat.service import ChatService
from src.app.features.internet.service import diagnose_internet


def run_service(profile, message, history=None, *, kb=None, answer=None, model_enabled=False):
    repository = Mock(spec=SubscriberRepository)
    repository.profile = AsyncMock(return_value=profile)
    repository.kb_search = AsyncMock(return_value=kb or {'results': []})
    async def mock_json(messages, validate, *, max_tokens):
        if max_tokens == 160:
            raise LLMError('В этом тесте используются резервные правила')
        return validate({'text': answer})

    model = SimpleNamespace(available=model_enabled, complete_json=AsyncMock(side_effect=mock_json))
    service = ChatService(repository, model, authorization='Bearer token-as-is')

    async def collect():
        return [event async for event in service.events(ChatRequest(message=message, history=history or []))]

    return asyncio.run(collect()), repository, model


@pytest.mark.parametrize(('msisdn', 'snippet'), [
    ('9000000001', 'белые списки'), ('9000000002', 'охлаждения'),
    ('9000000003', 'Абонентская плата не списана'), ('9000000004', 'Пакет интернета исчерпан'),
    ('9000000005', 'Баланс отрицательный'), ('9000000006', 'не подключена'),
    ('9000000007', 'Доступный интернет'), ('9000000008', 'APN'),
    ('9000000009', 'Баланс отрицательный'), ('9000000010', 'охлаждения'),
])
def test_internet_for_ten_profiles(profiles, msisdn, snippet):
    events, repository, model = run_service(profiles[msisdn], 'Не работает интернет')
    assert events[0]['type'] == 'status'
    assert events[-1]['type'] == 'message' and snippet in events[-1]['text']
    repository.profile.assert_awaited_once()
    repository.kb_search.assert_not_awaited()
    model.complete_json.assert_not_awaited()


def test_charges_11_and_account_card(profiles):
    events, repository, _ = run_service(profiles['9000000011'], 'Почему списались деньги?')
    assert events[-1]['type'] == 'card'
    assert {row['label'] for row in events[-1]['rows']} == {'Подписка А', 'Подписка Б'}
    repository.kb_search.assert_not_awaited()
    events, _, _ = run_service(profiles['9000000008'], 'Сколько у меня осталось ГБ?')
    assert any(row['label'] == 'Интернет' and '4,5' in row['value'] for row in events[-1]['rows'])


def test_apn_then_single_frontend_handoff(profiles):
    profile = profiles['9000000008']
    history = [
        {'role': 'user', 'content': 'Не работает интернет'},
        {'role': 'assistant', 'content': diagnose_internet(profile).text},
    ]
    events, repo, _ = run_service(profile, 'Не помогло, соедините меня с оператором', history)
    event = events[-1]
    assert event['type'] == 'handoff' and event['intent'] == 'internet'
    assert event['question'] == 'Не работает интернет'
    assert 'проверка APN предложена абоненту' in event['checked']
    # Сервис только выдаёт событие: /handoff вызовет фронтенд.
    repo.profile.assert_awaited_once()
    repo.kb_search.assert_not_awaited()


def test_apn_followup_without_operator_word_goes_to_handoff(profiles):
    profile = profiles['9000000008']
    history = [{'role': 'user', 'content': 'Не работает интернет'},
               {'role': 'assistant', 'content': diagnose_internet(profile).text}]
    events, _, _ = run_service(profile, 'Интернет всё ещё не работает', history)
    assert events[-1]['type'] == 'handoff'
    assert events[-1]['question'] == 'Не работает интернет'


def test_apn_followup_detects_new_earlier_cause(profiles):
    history = [{'role': 'user', 'content': 'Не работает интернет'},
               {'role': 'assistant', 'content': diagnose_internet(profiles['9000000008']).text}]
    events, _, _ = run_service(profiles['9000000005'], 'Не помогло', history)
    assert events[-1]['type'] == 'message' and 'Баланс отрицательный' in events[-1]['text']


def test_foreign_number_rejected_without_another_profile_query(profiles):
    repo = Mock(spec=SubscriberRepository)
    repo.profile = AsyncMock(return_value=profiles['9000000008'])
    repo.kb_search = AsyncMock()
    model = SimpleNamespace(available=False, complete_json=AsyncMock())
    service = ChatService(repo, model, authorization='Bearer opaque-token')

    async def run():
        return [event async for event in service.events(ChatRequest(
            message='Проверьте баланс номера +7 (900) 000-00-09'))]

    with pytest.raises(GuardError, match='только по номеру текущей сессии'):
        asyncio.run(run())
    repo.profile.assert_awaited_once()
    repo.kb_search.assert_not_awaited()
    model.complete_json.assert_not_awaited()


def test_invalid_mock_model_response_uses_handoff(profiles):
    kb = {'results': [{'title': 'Плата', 'text': 'Плата составляет 313 рублей.'}]}
    events, repo, model = run_service(profiles['9000000008'], 'Плата равна 318 рублей?',
                                      kb=kb, answer='Плата составляет 318 рублей.', model_enabled=True)
    assert events[-1]['type'] == 'handoff'
    assert all('318 рублей' not in event.get('text', '') for event in events)
    repo.kb_search.assert_awaited_once_with('Плата равна 318 рублей?')
    assert model.complete_json.await_count == 2  # классификация и формулировка


def test_valid_mock_model_response_only_uses_kb_facts(profiles):
    kb = {'results': [{'title': 'Условия', 'text': 'Плата составляет 313 рублей.'}]}
    events, _, model = run_service(profiles['9000000008'], 'Какая плата за опцию?',
                                   kb=kb, answer='Плата составляет 313 рублей.', model_enabled=True)
    assert events[-1] == {'type': 'message', 'text': 'Плата составляет 313 рублей.'}
    assert model.complete_json.await_count == 2  # классификация и формулировка


def test_unconfigured_model_uses_roaming_reference(profiles):
    events, _, model = run_service(profiles['9000000008'], 'Как работает роуминг?',
                                   kb={'results': [{'text': 'Информация о роуминге.'}]})
    assert events[-1]['buttons'][0]['label'] == 'Условия роуминга МОТИВа'
    assert all(event['type'] != 'handoff' for event in events)
    model.complete_json.assert_not_awaited()


@pytest.mark.parametrize(('message', 'intent'), [
    ('Не работает интернет', 'internet'), ('Нет интернета', 'internet'),
    ('Что с интернетом?', 'internet'), ('Сколько осталось интернета?', 'account'),
    ('Интернет не заработал', 'internet'), ('Интернет заработал', 'resolved'),
    ('Интернет не работает и списали деньги', 'internet'),
    ('Почему списали деньги за интернет?', 'charges'),
    ('Дата списания по тарифу', 'account'), ('Какая абонплата?', 'account'),
    ('Когда спишут абонентскую плату?', 'account'), ('Почему списались деньги?', 'charges'),
    ('За что списали?', 'charges'), ('Позвать оператора', 'operator'),
])
def test_intent_classification(message, intent):
    assert classify(message) == intent


def test_phone_number_formats():
    assert requested_phone_numbers('+7 (900) 000-00-09') == {'9000000009'}
    assert requested_phone_numbers('9000000008') == {'9000000008'}
    assert requested_phone_numbers('+7 (343) 123-45-67') == {'3431234567'}
    assert requested_phone_numbers('1234567890') == {'1234567890'}
    assert not requested_phone_numbers('Баланс 193,01 ₽')
