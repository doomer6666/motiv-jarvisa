"""Перенесённые и расширенные сценарии маршрутизации из origin/main."""
import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.app.features.chat.repository import SubscriberRepository
from src.app.features.chat.schemas import ChatRequest
from src.app.features.chat.service import ChatService
from src.app.lib.llm_client import LLMError
from src.app.shared.guard import GuardError


def jwt(number):
    payload = base64.urlsafe_b64encode(json.dumps({'subscriber_number': number}).encode()).decode().rstrip('=')
    return f'Bearer header.{payload}.signature'


def setup_service(profile, classification=None, *, token='Bearer test-session', model_available=True, kb=None):
    repository = Mock(spec=SubscriberRepository)
    repository.profile = AsyncMock(return_value=profile)
    repository.kb_search = AsyncMock(return_value=kb or {'results': []})
    model = SimpleNamespace(available=model_available, complete_json=AsyncMock())
    classifier = SimpleNamespace(classify=AsyncMock(return_value=classification))
    service = ChatService(repository, model, authorization=token, classifier=classifier)
    return service, repository, model, classifier


def collect(service, message, history=None):
    async def run():
        return [event async for event in service.events(ChatRequest(message=message, history=history or []))]
    return asyncio.run(run())


@pytest.mark.parametrize('message', ['Здравствуйте', 'Привет!', 'Специалист', 'Помогите, пожалуйста', '', '   '])
def test_greeting_and_empty_request_ask_for_clarification_without_network(profiles, message):
    service, repo, model, classifier = setup_service(profiles['9000000008'])
    events = collect(service, message)
    assert [event['type'] for event in events] == ['status', 'message']
    assert events[-1]['text'] == 'Чем помочь?'
    assert len(events[-1]['buttons']) == 3
    repo.profile.assert_not_awaited()
    classifier.classify.assert_not_awaited()
    model.complete_json.assert_not_awaited()


@pytest.mark.parametrize(('topic', 'expected'), [
    ('off_topic', 'Я помогаю с услугами Мотива'),
    ('unclear', 'Чем помочь?'),
])
def test_classifier_scope_stays_in_chat_without_profile_or_handoff(profiles, topic, expected):
    result = {'topic': topic, 'intent': None, 'confidence': 0.95}
    service, repo, _, classifier = setup_service(profiles['9000000008'], result)
    events = collect(service, 'Посоветуй фильм')
    assert [event['type'] for event in events] == ['status', 'message']
    assert expected in events[-1]['text']
    repo.profile.assert_not_awaited()
    repo.kb_search.assert_not_awaited()
    classifier.classify.assert_awaited_once()


def test_name_without_model_asks_to_clarify_without_profile(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000008'], model_available=False)
    events = collect(service, 'Алексей')
    assert events[-1]['text'] == 'Чем помочь?'
    repo.profile.assert_not_awaited()
    classifier.classify.assert_not_awaited()


def test_obvious_off_topic_fallback_without_model(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000008'], model_available=False)
    events = collect(service, 'Посоветуй фильм на вечер')
    assert 'услугами Мотива' in events[-1]['text']
    assert all(event['type'] != 'handoff' for event in events)
    repo.profile.assert_not_awaited()
    classifier.classify.assert_not_awaited()


def test_mistaken_payment_goes_to_operator_with_region_without_model(profiles):
    profile = profiles['9000000008']
    profile['owner']['region'] = {'name': 'Урал'}
    service, repo, model, classifier = setup_service(profile)
    events = collect(service, 'Верните ошибочный платёж')
    assert [event['type'] for event in events] == ['status', 'status', 'handoff']
    assert 'ошибочного платежа' in events[-1]['summary']
    assert 'Урал' in events[-1]['summary']
    assert events[-1]['checked'] == ['Профиль абонента']
    repo.profile.assert_awaited_once()
    classifier.classify.assert_not_awaited()
    model.complete_json.assert_not_awaited()


@pytest.mark.parametrize('message', ['Верните деньги за услугу', 'Хочу возврат денег за списание',
                                     'Спасибо, верните деньги за услугу'])
def test_refund_request_is_never_handled_as_ordinary_charges(profiles, message):
    service, repo, _, classifier = setup_service(profiles['9000000011'])
    events = collect(service, message)
    assert events[-1]['type'] == 'handoff'
    assert events[-1]['question'] == message
    assert 'возврат' in events[-1]['summary'].casefold()
    classifier.classify.assert_not_awaited()
    repo.kb_search.assert_not_awaited()


@pytest.mark.parametrize(('intent', 'msisdn', 'event_type', 'expected'), [
    ('internet_not_working', '9000000003', 'message', '193,01 ₽'),
    ('slow_internet', '9000000005', 'message', '52,34 ₽'),
    ('get_tariff', '9000000008', 'card', 'Тариф, баланс и остатки'),
    ('get_balance', '9000000008', 'card', 'Тариф, баланс и остатки'),
    ('subscription_fee_date', '9000000008', 'card', 'Тариф, баланс и остатки'),
    ('data_limit', '9000000008', 'card', 'Тариф, баланс и остатки'),
    ('dispute_charge', '9000000011', 'card', 'Списания по платным услугам'),
    ('no_signal', '9000000008', 'handoff', 'Не удалось подготовить проверенный ответ'),
    ('payment_not_received', '9000000008', 'handoff', 'требует проверки оператором'),
    ('block_or_unblock_number', '9000000008', 'handoff', 'требует проверки оператором'),
    ('change_tariff', '9000000008', 'handoff', 'Не удалось подготовить проверенный ответ'),
])
def test_model_intents_are_connected_to_existing_features(profiles, intent, msisdn, event_type, expected):
    result = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, _, classifier = setup_service(profiles[msisdn], result)
    events = collect(service, 'Пожалуйста, помогите по моему запросу')
    assert events[-1]['type'] == event_type
    assert expected in (events[-1].get('text') or events[-1].get('title') or events[-1].get('summary'))
    repo.profile.assert_awaited_once()
    classifier.classify.assert_awaited_once()


def test_refund_takes_priority_over_apn_followup(profiles):
    service, _, _, classifier = setup_service(profiles['9000000008'])
    history = [{'role': 'user', 'content': 'Не работает интернет'},
               {'role': 'assistant', 'content': 'Проверьте настройки APN.'}]
    events = collect(service, 'Интернет не работает, верните деньги за услугу', history)
    assert events[-1]['type'] == 'handoff'
    assert 'возврат' in events[-1]['summary'].casefold()
    classifier.classify.assert_not_awaited()


@pytest.mark.parametrize('message', ['Оспариваю списание абонплаты', 'Не согласен со списанием за услугу'])
def test_explicit_dispute_is_handed_to_operator(profiles, message):
    service, repo, _, classifier = setup_service(profiles['9000000011'])
    events = collect(service, message)
    assert events[-1]['type'] == 'handoff'
    assert 'оспаривает списание' in events[-1]['summary']
    assert events[-1]['intent'] == 'dispute_charge'
    repo.profile.assert_awaited_once()
    classifier.classify.assert_not_awaited()


def test_mixed_off_topic_and_charges_uses_charge_feature(profiles):
    result = {'topic': 'on_topic', 'intent': 'dispute_charge', 'confidence': 0.9}
    service, repo, _, _ = setup_service(profiles['9000000011'], result)
    events = collect(service, 'Какая погода и почему списали деньги?')
    assert events[-1]['type'] == 'card'
    assert {row['label'] for row in events[-1]['rows']} == {'Подписка А', 'Подписка Б'}
    repo.profile.assert_awaited_once()


def test_contextual_roaming_question_is_passed_with_history(profiles):
    result = {'topic': 'on_topic', 'intent': 'roaming', 'confidence': 0.95}
    service, repo, _, classifier = setup_service(profiles['9000000008'], result)
    history = [{'role': 'user', 'content': 'Как у Мотива работает роуминг?'},
               {'role': 'assistant', 'content': 'Уточните страну.'}]
    events = collect(service, 'А в Турции?', history)
    classifier.classify.assert_awaited_once_with('А в Турции?', history)
    repo.kb_search.assert_awaited_once_with('роуминг А в Турции?')
    assert events[-1]['type'] == 'handoff'  # нет статьи в моковой базе знаний


@pytest.mark.parametrize('intent', ['roaming', 'modem_settings'])
def test_reference_intents_search_knowledge_instead_of_internet_diagnosis(profiles, intent):
    result = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, _, _ = setup_service(profiles['9000000003'], result)
    events = collect(service, 'Нужна справка по связи в поездке')
    repo.kb_search.assert_awaited_once()
    assert events[-1]['type'] == 'handoff'  # статьи нет, денежная диагностика не запускается
    assert all('193,01' not in event.get('text', '') for event in events)


def test_mapped_service_action_only_yields_confirmable_button(profiles):
    profile = profiles['9000000004']
    profile['available_services'][0].update(price_rub=230, period='разово', conditions='Условия пакета.')
    result = {'topic': 'on_topic', 'intent': 'activate_service', 'confidence': 0.9}
    service, repo, _, _ = setup_service(profile, result)
    event = collect(service, 'Подключите ещё 3 ГБ')[-1]
    assert event['buttons'][0]['kind'] == 'service'
    assert event['buttons'][0]['service_id'] == 1740
    assert event['buttons'][0]['action'] == 'activate'
    assert '230,00 ₽' in event['text'] and 'кодом из SMS' in event['text']
    repo.profile.assert_awaited_once()


def test_mapped_deactivation_only_yields_confirmable_button(profiles):
    profile = profiles['9000000007']
    profile['available_services'][3].update(price_rub=0, period='ежемесячно', conditions='Условия услуги.')
    result = {'topic': 'on_topic', 'intent': 'deactivate_service', 'confidence': 0.9}
    service, repo, _, _ = setup_service(profile, result)
    event = collect(service, 'Отключить «Доступный интернет»')[-1]
    assert event['buttons'][0]['kind'] == 'service'
    assert event['buttons'][0]['service_id'] == 2027
    assert event['buttons'][0]['action'] == 'deactivate'
    repo.profile.assert_awaited_once()


def test_foreign_number_in_jwt_is_rejected_before_model_and_profile(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000001'], token=jwt('79000000001'))
    with pytest.raises(GuardError, match='только по номеру'):
        collect(service, 'Какой баланс у +7 (900) 000-00-02?')
    repo.profile.assert_not_awaited()
    classifier.classify.assert_not_awaited()


def test_matching_number_is_redacted_before_classifier_and_handoff(profiles):
    result = {'topic': 'on_topic', 'intent': None, 'confidence': 0.8}
    service, repo, _, classifier = setup_service(profiles['9000000001'], result, token=jwt('79000000001'))
    events = collect(service, 'Переход с номера +7 (900) 000-00-01', [
        {'role': 'user', 'content': 'Мой номер 9000000001'},
    ])
    classifier.classify.assert_awaited_once_with('Переход с номера [номер телефона]', [
        {'role': 'user', 'content': 'Мой номер [номер телефона]'},
    ])
    assert events[-1]['type'] == 'handoff'
    assert '9000000001' not in str(events[-1])
    repo.profile.assert_awaited_once()


def test_status_precedes_model_and_profile(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000008'])

    async def run():
        stream = service.events(ChatRequest(message='Сколько денег?'))
        assert (await anext(stream))['type'] == 'status'
        classifier.classify.assert_not_awaited()
        repo.profile.assert_not_awaited()
        await stream.aclose()

    asyncio.run(run())


def test_failed_classifier_falls_back_to_existing_diagnostic_rules(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000003'])
    classifier.classify.side_effect = LLMError('Модель недоступна.')
    events = collect(service, 'Не работает интернет')
    assert events[-1]['type'] == 'message' and '193,01 ₽' in events[-1]['text']
    repo.profile.assert_awaited_once()
    classifier.classify.assert_awaited_once()


@pytest.mark.parametrize(('intent', 'message', 'prefix'), [
    ('no_signal', 'Только SOS, нет звонков', 'нет сотовой связи '),
    ('change_tariff', 'Какие тарифы дешевле?', 'тарифы '),
])
def test_signal_and_tariff_questions_use_verified_kb_only(profiles, intent, message, prefix):
    fact = 'Условия доступны в приложении оператора.'
    classification = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, model, classifier = setup_service(
        profiles['9000000008'], classification, kb={'results': [{'title': 'Справка', 'text': fact}]},
    )

    async def phrasing(messages, validate, *, max_tokens):
        return validate({'text': fact})

    model.complete_json.side_effect = phrasing
    events = collect(service, message)
    assert events[-1] == {'type': 'message', 'text': fact}
    repo.profile.assert_awaited_once()
    repo.kb_search.assert_awaited_once_with(prefix + message)
    classifier.classify.assert_awaited_once()
    model.complete_json.assert_awaited_once()


@pytest.mark.parametrize('intent', ['no_signal', 'change_tariff'])
def test_signal_and_tariff_fallback_to_handoff_when_no_article(profiles, intent):
    classification = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, model, _ = setup_service(profiles['9000000008'], classification)
    events = collect(service, 'Помогите по вопросу')
    assert events[-1]['type'] == 'handoff'
    repo.kb_search.assert_awaited_once()
    model.complete_json.assert_not_awaited()


def test_thanks_without_history_clarifies_but_thanks_after_dialog_is_resolved(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000008'])
    assert collect(service, 'Да, спасибо')[-1]['text'] == 'Чем помочь?'
    assert collect(service, 'Спасибо', [{'role': 'user', 'content': 'Где мой баланс?'},
                                        {'role': 'assistant', 'content': 'Ваш баланс показан выше.'}])[-1]['text'] == 'Рад, что смог помочь!'
    assert collect(service, 'Интернет заработал')[-1]['text'] == 'Рад, что смог помочь!'
    repo.profile.assert_not_awaited()
    classifier.classify.assert_not_awaited()
