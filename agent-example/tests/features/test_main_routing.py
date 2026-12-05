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
    ('unclear', 'Уточните, пожалуйста'),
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
    assert 'Уточните, пожалуйста' in events[-1]['text']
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
    ('no_signal', '9000000008', 'message', 'авиарежим'),
    ('payment_not_received', '9000000008', 'message', 'История платежей'),
    ('block_or_unblock_number', '9000000008', 'handoff', 'требует проверки оператором'),
    ('change_tariff', '9000000008', 'handoff', 'Для смены тарифа нужен оператор'),
])
def test_model_intents_are_connected_to_existing_features(profiles, intent, msisdn, event_type, expected):
    result = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, _, classifier = setup_service(profiles[msisdn], result)
    events = collect(service, 'Пожалуйста, помогите с услугами Мотива')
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


def test_contextual_roaming_question_searches_country_with_history(profiles):
    result = {'topic': 'on_topic', 'intent': 'roaming', 'confidence': 0.95}
    service, repo, _, classifier = setup_service(profiles['9000000008'], result)
    history = [{'role': 'user', 'content': 'Как у Мотива работает роуминг?'},
               {'role': 'assistant', 'content': 'Уточните страну.'}]
    events = collect(service, 'А в Турции?', history)
    classifier.classify.assert_not_awaited()
    repo.kb_search.assert_awaited_once_with('роуминг турции')
    assert events[-1]['buttons'][0]['label'] == 'Условия роуминга МОТИВа'


@pytest.mark.parametrize('intent', ['roaming', 'modem_settings'])
def test_reference_intents_search_knowledge_instead_of_internet_diagnosis(profiles, intent):
    result = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, _, _ = setup_service(profiles['9000000003'], result)
    events = collect(service, 'Нужна справка по связи в поездке')
    repo.kb_search.assert_awaited_once()
    assert events[-1]['type'] == 'message'  # при отсутствии статьи остаёмся в чате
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
    classifier.classify.assert_not_awaited()
    model.complete_json.assert_awaited_once()


@pytest.mark.parametrize('intent', ['no_signal', 'modem_settings'])
def test_signal_and_modem_use_guidance_when_no_article(profiles, intent):
    classification = {'topic': 'on_topic', 'intent': intent, 'confidence': 0.9}
    service, repo, model, _ = setup_service(profiles['9000000008'], classification)
    events = collect(service, 'Помогите с услугами Мотива')
    assert events[-1]['type'] == 'message'
    assert all(event['type'] != 'handoff' for event in events)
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


@pytest.mark.parametrize(('message', 'fragment'), [
    ('Нет связи', 'Что показывает телефон'),
    ('Роуминг', 'В какой стране'),
    ('Настройки и режим модема', 'раздачу с телефона'),
])
def test_short_topics_ask_specific_question_despite_wrong_scope(profiles, message, fragment):
    service, repo, _, _ = setup_service(profiles['9000000008'], {'topic': 'off_topic'})
    event = collect(service, message)[-1]
    assert event['type'] == 'message' and fragment in event['text']
    repo.profile.assert_not_awaited()


@pytest.mark.parametrize('configured', [False, True])
def test_tariff_execution_has_one_handoff_even_with_article(profiles, configured):
    service, repo, _, _ = setup_service(
        profiles['9000000008'], {'topic': 'on_topic', 'intent': 'get_tariff'},
        model_available=configured, kb={'results': [{'title': 'Тарифы', 'text': 'Описание тарифа.'}]})
    events = collect(service, 'Хочу сменить тариф')
    assert [e['type'] for e in events].count('handoff') == 1
    assert 'Смену тарифа оформляет оператор' in events[-2]['text']
    assert events[-1]['intent'] == 'change_tariff'
    assert events[-1]['question'] == 'Хочу сменить тариф'
    assert 'сменить тариф' in events[-1]['summary']
    repo.kb_search.assert_not_awaited()


def test_mixed_charge_question_survives_wrong_topic(profiles):
    service, repo, _, _ = setup_service(profiles['9000000011'], {'topic': 'off_topic'})
    event = collect(service, 'Какая завтра погода и почему у меня списали деньги?')[-1]
    assert event['type'] == 'card' and 'Списания по платным услугам' in event['title']
    repo.kb_search.assert_not_awaited()


@pytest.mark.parametrize(('number', 'event_type', 'expected'), [
    ('9000000004', 'message', 'Пакет интернета исчерпан'),
    ('9000000003', 'message', 'Абонентская плата не списана'),
    ('9000000010', 'message', 'период охлаждения'),
    ('9000000008', 'message', 'осталось 4,5 ГБ'),
])
def test_exhaustion_reads_profile_and_obeys_priority(profiles, number, event_type, expected):
    service, _, _, _ = setup_service(profiles[number], {'topic': 'unclear'})
    event = collect(service, 'Исчерпан пакет')[-1]
    assert event['type'] == event_type and expected in (event.get('text') or event['title'])


def test_scoped_roaming_followup_uses_country_and_prior_service(profiles):
    fact = 'Условия интернета в Турции зависят от тарифа.'
    kb = {'results': [
        {'section': 'Грузия', 'text': 'Условия для другой страны.'},
        {'section': 'Турция', 'text': fact},
    ]}
    service, repo, model, _ = setup_service(profiles['9000000008'], {'topic': 'off_topic'}, kb=kb)
    history = [{'role': 'user', 'content': 'Сколько стоит интернет в роуминге в Грузии?'}]

    async def phrasing(messages, validate, *, max_tokens):
        payload = json.loads(messages[-1]['content'])
        assert 'интернет' in payload['question'] and 'Турции' in payload['question']
        assert [f['section'] for f in payload['facts']] == ['Турция']
        return validate({'text': fact})

    model.complete_json.side_effect = phrasing
    assert collect(service, 'А в Турции?', history)[-1]['text'] == fact
    assert 'Грузии' not in repo.kb_search.await_args.args[0]
    repo.kb_search.return_value = {'results': kb['results'][:1]}
    event = collect(service, 'А в Турции?', history)[-1]
    assert event['buttons'][0]['label'] == 'Условия роуминга МОТИВа' and event['type'] == 'message'
    model.complete_json.assert_awaited_once()


@pytest.mark.parametrize(('entry', 'selection', 'keyword'), [
    ('Нет связи', 0, 'нет сотовой связи'),
    ('Нет связи', 1, 'нет сотовой связи'),
    ('Настройки и режим модема', 0, 'раздача интернета'),
    ('Настройки и режим модема', 1, 'APN модема'),
])
def test_clarification_buttons_continue_to_relevant_search(profiles, entry, selection, keyword):
    service, repo, _, _ = setup_service(profiles['9000000008'], model_available=False)
    prompt = collect(service, entry)[-1]
    message = prompt['buttons'][selection]['text']
    history = [{'role': 'user', 'content': entry}, {'role': 'assistant', 'content': prompt['text']}]
    assert collect(service, message, history)[-1]['type'] == 'message'
    assert keyword in repo.kb_search.await_args.args[0]


def test_country_answer_after_roaming_prompt_and_switch_of_topic(profiles):
    service, repo, _, _ = setup_service(profiles['9000000008'], model_available=False)
    prompt = collect(service, 'Роуминг')[-1]
    history = [{'role': 'user', 'content': 'Роуминг'}, {'role': 'assistant', 'content': prompt['text']}]
    event = collect(service, 'турция', history)[-1]
    assert 'Не удалось подтвердить условия' in event['text']  # фиктивная БЗ не нашла страну
    repo.kb_search.assert_awaited_once_with('роуминг турция')
    event = collect(service, 'Какая в Турции погода?', history)[-1]
    assert event['type'] == 'message' and 'помогаю с услугами' in event['text']
    repo.kb_search.assert_awaited_once()


@pytest.mark.parametrize(('message', 'result'), [
    ('мяу', {'topic': 'on_topic', 'intent': 'change_tariff'}),
    ('!!!', None),
    ('🤷', None),
    ('бдыщ трям', {'topic': 'on_topic', 'intent': None}),
    ('бдыщ трям', {'topic': 'unclear', 'intent': None}),
    ('бдыщ трям', {'topic': 'on_topic', 'intent': 'block_or_unblock_number'}),
    ('сегодня я видел красивое облако', None),
    ('Назови имя оператора этого фильма', {'topic': 'off_topic', 'intent': None}),
    ('Оператор', None),
    ('Верните деньги за авиабилет', {'topic': 'off_topic', 'intent': None}),
])
def test_unrelated_or_unclear_messages_never_trigger_handoff(profiles, message, result):
    service, repo, model, _ = setup_service(profiles['9000000008'], result, model_available=result is not None)
    events = collect(service, message)
    assert [event['type'] for event in events] == ['status', 'message']
    assert 'услугами Мотива' in events[-1]['text']
    repo.profile.assert_not_awaited()
    repo.kb_search.assert_not_awaited()
    model.complete_json.assert_not_awaited()


def test_unknown_query_clarifies_after_classifier_failure(profiles):
    service, repo, _, classifier = setup_service(profiles['9000000008'])
    classifier.classify.side_effect = LLMError('Провайдер недоступен')
    events = collect(service, 'хрясь брысь')
    assert [event['type'] for event in events] == ['status', 'message']
    repo.profile.assert_not_awaited()
    repo.kb_search.assert_not_awaited()


@pytest.mark.parametrize(('payments', 'fragment'), [
    ([], 'В доступной истории недавних пополнений нет.'),
    ([{'sum': 500}], 'В истории есть недавние пополнения.'),
    (None, 'История платежей сейчас недоступна.'),
])
def test_missing_payment_shows_safe_profile_facts_before_handoff(profiles, payments, fragment):
    profile = profiles['9000000008']
    profile['billing']['payment'] = payments
    service, repo, _, _ = setup_service(profile, model_available=False)
    question = 'Пополнил баланс на 700 рублей, деньги не поступили'
    events = collect(service, question)
    result = events[-1]
    assert result['type'] == 'message'
    assert fragment in result['text'] and '120,00 ₽' in result['text']
    assert '700' not in result['text'] and '500' not in result['text']
    assert 'handoff' not in [event['type'] for event in events]
    assert result['buttons'][0]['label'] == 'Позвать оператора'
    repo.profile.assert_awaited_once()
    history = [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': result['text']}]
    assert collect(service, result['buttons'][0]['text'], history)[-1]['question'] == question


@pytest.mark.parametrize('message', [
    'Деньги не дошли. Прошу зачислить платёж вручную',
    'Ваш сотрудник направил запрос по коррекции баланса. Когда его скорректируют?',
])
def test_manual_payment_review_is_handed_to_operator(profiles, message):
    result = {'topic': 'on_topic', 'intent': 'payment_not_received', 'confidence': 0.95}
    service, repo, model, _ = setup_service(profiles['9000000008'], result)
    model.complete_json.side_effect = LLMError('Провайдер недоступен')
    event = collect(service, message)[-1]
    assert event['type'] == 'handoff' and event['intent'] == 'payment_not_received'
    assert event['question'] == message
    repo.kb_search.assert_not_awaited()


@pytest.mark.parametrize('message', [
    'Не работает связь', 'Мобильная связь не работает', 'Почему нет связи?',
    'Пропала сеть', 'Нет мобильной сети', 'У меня пропала сотовая связь',
])
def test_signal_paraphrases_ask_the_same_question(profiles, message):
    service, repo, _, classifier = setup_service(profiles['9000000008'], {'topic': 'off_topic'})
    expected = collect(service, 'Нет связи')[-1]
    assert collect(service, message)[-1] == expected
    classifier.classify.assert_not_awaited()
    repo.profile.assert_not_awaited()
    repo.kb_search.assert_not_awaited()


@pytest.mark.parametrize('message', [
    'Лагает интернет', 'инет лагает', 'интернет тормозит', 'тупит мобильный интернет',
    'Медленный интернет', 'Долго грузится мобильный интернет',
])
def test_slow_internet_paraphrases_run_profile_diagnostics(profiles, message):
    result = {'topic': 'on_topic', 'intent': None, 'confidence': .95}
    service, repo, _, classifier = setup_service(profiles['9000000003'], result)
    events = collect(service, message)
    assert events[-1]['type'] == 'message' and '193,01 ₽' in events[-1]['text']
    assert all(event['type'] != 'handoff' for event in events)
    repo.profile.assert_awaited_once()
    repo.kb_search.assert_not_awaited()
    classifier.classify.assert_not_awaited()


@pytest.mark.parametrize(('place', 'query_place'), [
    ('Турция', 'турция'), ('А в Казахстане?', 'казахстане'),
    ('Южная Корея', 'южная корея'), ('ОАЭ', 'оаэ'), ('Turkey', 'turkey'),
])
def test_roaming_keeps_country_in_context_without_matching_article(profiles, place, query_place):
    kb = {'results': [{'title': 'Роуминг в Грузии', 'text': 'Данные о другой стране.'}]}
    service, repo, model, _ = setup_service(profiles['9000000008'], kb=kb)
    ask = collect(service, 'Роуминг')[-1]
    events = collect(service, place, [{'role': 'user', 'content': 'Роуминг'},
                                      {'role': 'assistant', 'content': ask['text']}])
    assert all(event['type'] != 'handoff' for event in events)
    assert 'Не удалось подтвердить условия' in events[-1]['text']
    assert events[-1]['buttons'][0]['kind'] == 'link'
    repo.kb_search.assert_awaited_once_with(f'роуминг {query_place}')
    model.complete_json.assert_not_awaited()


@pytest.mark.parametrize('failure', ['unrelated_article', 'timeout', 'invalid_answer', 'empty'])
def test_tethering_button_has_instruction_even_when_kb_or_model_fails(profiles, failure):
    from src.app.lib.stand_client import StandError

    article = {'title': 'Раздача интернета', 'text': 'Точка доступа включается на телефоне.'}
    service, repo, model, _ = setup_service(
        profiles['9000000008'], kb={'results': [article]} if failure == 'invalid_answer' else {},
    )
    if failure == 'unrelated_article':
        repo.kb_search.return_value = {'results': [{'title': 'Детализация', 'text': 'История операций.'}]}
    elif failure == 'timeout':
        repo.kb_search.side_effect = StandError('Стенд временно недоступен.')
    elif failure == 'invalid_answer':
        model.complete_json.side_effect = LLMError('Проверка ответа не пройдена')

    ask = collect(service, 'Режим модема')[-1]
    history = [{'role': 'user', 'content': 'Режим модема'}, {'role': 'assistant', 'content': ask['text']}]
    choice = ask['buttons'][0]['text']
    events = collect(service, choice, history)
    assert all(event['type'] != 'handoff' for event in events)
    assert 'Android' in events[-1]['text'] and 'iPhone' in events[-1]['text']
    assert all(button['kind'] == 'link' for button in events[-1]['buttons'])
    if failure != 'invalid_answer':
        model.complete_json.assert_not_awaited()


@pytest.mark.parametrize(('question', 'fragment'), [
    ('исчерпан пакет', '22,8 ГБ'), ('Кончились гигабайты', '22,8 ГБ'),
    ('Пакет минут закончился', '120 мин'), ('Закончились SMS', '7 SMS'),
])
def test_package_exhaustion_reply_reads_requested_resource(profiles, question, fragment):
    profile = profiles['9000000008']
    profile['billing']['resourcePack'][0]['volume'] = '22.8'
    service, _, _, _ = setup_service(profile, {'topic': 'unclear'})
    event = collect(service, question)[-1]
    assert event['type'] == 'message' and fragment in event['text']
    if 'ГБ' in fragment:
        assert event['buttons'][0]['label'] == 'Проверить интернет'


def test_new_signal_question_after_apn_does_not_handoff(profiles):
    service, repo, _, _ = setup_service(profiles['9000000008'])
    history = [{'role': 'user', 'content': 'Не работает интернет'},
               {'role': 'assistant', 'content': 'Проверьте настройки точки доступа APN.'}]
    events = collect(service, 'Не работает связь', history)
    assert events[-1]['type'] == 'message' and 'Что показывает телефон?' in events[-1]['text']
    assert all(event['type'] != 'handoff' for event in events)
    repo.profile.assert_not_awaited()


def test_payment_handoff_summary_labels_extracted_values_as_user_report(profiles):
    result = {'topic': 'on_topic', 'intent': 'payment_not_received', 'confidence': .95}
    service, repo, model, _ = setup_service(profiles['9000000008'], result)

    async def extraction(messages, validate, *, max_tokens):
        return validate({'amount': '150 ₽', 'date': 'вчера', 'service': None})

    model.complete_json.side_effect = extraction
    event = collect(service, '150 ₽ не поступили вчера. Прошу зачислить платёж вручную.')[-1]
    assert event['type'] == 'handoff'
    assert 'По словам абонента: сумма — 150 ₽, дата — вчера.' in event['summary']
    repo.kb_search.assert_not_awaited()
