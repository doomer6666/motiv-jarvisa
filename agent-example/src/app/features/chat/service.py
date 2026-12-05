"""Оркестрация диалога: классификация, правила и безопасные действия."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator

from src.app.features.account.cards import package_status_event, tariff_card
from src.app.features.account.service import charges_event, payment_status_event
from src.app.features.account.service_actions import service_action_event
from src.app.features.internet.service import diagnose_internet
from src.app.lib.llm_client import LLMClient, LLMError
from src.app.shared.profile import internet_volume
from src.app.lib.stand_client import StandError
from src.app.shared.guard import (
    GuardError, check_subscriber, is_foreign_number, redact_numbers, require_bearer,
)
from .classifier import IntentClassifier
from .extraction import extract_fields
from .intents import classify, mistaken_payment, wants_dispute, wants_refund
from .phrasing import phrase
from .reference import reference_fallback
from .repository import SubscriberRepository
from .schemas import ChatRequest
from .support_topics import (
    clarification, country_followup, explicit_intent, has_support_terms, is_unexplained_fragment,
    known_unsupported_request, location_articles, normalized, reports_exhaustion, roaming_subject,
    requires_payment_review, tariff_advice,
)

logger = logging.getLogger(__name__)
_GREETING = re.compile(
    r'(?:здравствуйте|привет|добрый день|доброе утро|добрый вечер|специалист|'
    r'помогите(?:,? пожалуйста)?)[.!?\s]*', re.IGNORECASE,
)
_OFF_TOPIC = re.compile(r'фильм|погод|рецепт|борщ|футбольн\w*\s+матч', re.IGNORECASE)
_THANKS_ONLY = re.compile(r'(?:(?:да|ага)[,\s]+)?(?:спасибо|благодарю)(?:\s+(?:вам|большое|огромное|вас))*[.!?\s]*',
                          re.IGNORECASE)
# Маршруты для известных классов.
_ROUTES = {
    'internet_not_working': 'internet', 'slow_internet': 'internet',
    'get_tariff': 'account', 'subscription_fee_date': 'account',
    'data_limit': 'account', 'get_balance': 'account',
    'dispute_charge': 'charges', 'payment_not_received': 'payment_status',
    'activate_service': 'activate_service', 'deactivate_service': 'deactivate_service',
    # Справка по связи и выбору тарифа — только по проверенной БЗ; никаких действий на стенде.
    'roaming': 'general', 'modem_settings': 'general',
    'no_signal': 'general', 'change_tariff': 'handoff',
}


def _clarify(*, rephrase: bool = False) -> dict:
    text = ('Я помогаю с услугами Мотива. Уточните, пожалуйста, что вы хотите узнать или сделать.'
            if rephrase else 'Чем помочь?')
    return {'type': 'message', 'text': text, 'buttons': [
        {'kind': 'reply', 'label': 'Интернет', 'text': 'Не работает интернет'},
        {'kind': 'reply', 'label': 'Баланс', 'text': 'Проверить баланс'},
        {'kind': 'reply', 'label': 'Списания', 'text': 'Почему списали деньги?'},
    ]}


def _previous_question(history: list[dict], current: str) -> str:
    for item in reversed(history):
        if item['role'] == 'user' and item['content'].strip() and classify(item['content']) != 'operator':
            return item['content'].strip()[:2000]
    return current[:2000]


def _apn_was_suggested(history: list[dict]) -> bool:
    for item in reversed(history):
        if item['role'] == 'assistant':
            return 'APN' in item['content']
    return False


def _still_not_working(message: str) -> bool:
    text = message.casefold().replace('ё', 'е')
    return bool(re.match(
        r'(?:нет,? )?(?:не помогло|не заработало|все еще не работает|проблема сохраняется)\b', text,
    ))


def _handoff(question: str, checked: list[str], *, intent: str | None = 'general',
             summary: str = 'Нужна помощь оператора по вопросу абонента.') -> dict:
    # /handoff вызовет фронтенд при получении события; дубль не создаём.
    return {'type': 'handoff', 'summary': summary, 'question': question[:2000],
            'checked': checked, 'intent': intent}


def _operator_handoff(profile: dict, question: str, intent: str | None, *,
                      refund: bool = False, mistaken: bool = False, dispute: bool = False) -> dict:
    owner = profile.get('owner') if isinstance(profile.get('owner'), dict) else {}
    region = owner.get('region')
    if isinstance(region, dict):
        region = region.get('name')
    if mistaken:
        reason = 'Возврат ошибочного платежа требует проверки оператором.'
    elif refund:
        reason = 'Запрос на возврат денег требует проверки оператором.'
    elif dispute:
        reason = 'Абонент оспаривает списание; нужна проверка оператора.'
    elif intent == 'change_tariff':
        reason = 'Абонент хочет сменить тариф. Для смены тарифа нужен оператор.'
    elif intent == 'payment_not_received':
        reason = 'Абоненту нужна проверка незачисленного платежа или коррекции баланса.'
    else:
        reason = 'Вопрос по услугам Мотива требует проверки оператором.'
    summary = f'{reason} Вопрос абонента: {question[:1500]}'
    if isinstance(region, str) and region.strip():
        summary += f' Регион: {region.strip()}.'
    return _handoff(question, ['Профиль абонента'], intent=intent, summary=summary)


def _articles(kb: dict) -> list[dict]:
    results = kb.get('results')
    if not isinstance(results, list):
        return []
    return [
        {'title': (item.get('title') if isinstance(item.get('title'), str) else '')[:300],
         'section': (item.get('section') if isinstance(item.get('section'), str) else '')[:300],
         'text': item['text'][:4000]}
        for item in results[:5] if isinstance(item, dict) and isinstance(item.get('text'), str)
    ]


class ChatService:
    def __init__(self, repository: SubscriberRepository, model: LLMClient,
                 verification_url: str = '', *, authorization: str | None = None,
                 whitelist_url: str = '', classifier: IntentClassifier | None = None):
        self.repository = repository
        self.model = model
        self.authorization = authorization
        self.verification_url = verification_url
        self.whitelist_url = whitelist_url
        self.classifier = classifier or IntentClassifier(model)

    def _diagnose(self, profile: dict):
        return diagnose_internet(profile, verification_url=self.verification_url,
                                 whitelist_url=self.whitelist_url)

    async def events(self, request: ChatRequest) -> AsyncIterator[dict]:
        authorization = require_bearer(self.authorization)
        needs_profile = check_subscriber(request.message, authorization)
        message = redact_numbers(request.message.strip())
        history = [
            {'role': item['role'], 'content': redact_numbers(item['content'])}
            for item in request.history
            if item.get('role') in ('user', 'assistant') and isinstance(item.get('content'), str)
        ]
        profile = None

        async def get_profile() -> dict:
            nonlocal profile
            if profile is None:
                profile = await self.repository.profile()
                # Даже совпавший JWT-claim не заменяет проверку данных стенда.
                if is_foreign_number(request.message, profile):
                    raise GuardError('Я могу проверить данные только по номеру текущей сессии.')
            return profile

        yield {'type': 'status', 'label': 'Разбираю ваш запрос…'}
        if needs_profile:
            yield {'type': 'status', 'label': 'Получаю данные абонента…'}
            await get_profile()

        local = classify(message)
        if not message or _GREETING.fullmatch(message):
            yield _clarify()
            return
        refund, dispute, mistaken = wants_refund(message), wants_dispute(message), mistaken_payment(message)
        # Одно упоминание денег не делает запрос обращением к оператору связи.
        billing_dispute = (refund or dispute) and (mistaken or has_support_terms(message))
        if billing_dispute:
            yield {'type': 'status', 'label': 'Готовлю обращение оператору…'}
            yield _operator_handoff(await get_profile(), message, None if mistaken else 'dispute_charge',
                                    refund=refund, mistaken=mistaken, dispute=dispute)
            return

        if local == 'resolved':
            # Благодарность без контекста не говорит, какой вопрос был решён.
            if not history and _THANKS_ONLY.fullmatch(message):
                yield _clarify()
            else:
                yield {'type': 'message', 'text': 'Рад, что смог помочь!'}
            return
        if local == 'operator':
            question = _previous_question(history, message)
            if normalized(message) == 'оператор' and not has_support_terms(question):
                yield _clarify(rephrase=True)
                return
            previous_intent = classify(question)
            yield {'type': 'status', 'label': 'Готовлю обращение оператору…'}
            subscriber = await get_profile()
            if previous_intent == 'internet':
                diagnosis = self._diagnose(subscriber)
                checked = diagnosis.checked
                summary = 'Абонент сообщил о проблеме с интернетом и попросил оператора.'
                if diagnosis.reason == 'all_clear' and _apn_was_suggested(history):
                    checked = checked + ['проверка APN предложена абоненту']
                    summary = 'Проблема с интернетом сохраняется; абоненту предложена проверка APN.'
                yield _handoff(question, checked, intent='internet', summary=summary)
            else:
                yield _operator_handoff(subscriber, question, previous_intent)
            return

        country = country_followup(message, history)
        classified_intent = explicit_intent(message, local, country)
        if (_apn_was_suggested(history)
                and (local == 'internet' or _still_not_working(message))
                and classified_intent not in ('roaming', 'modem_settings', 'no_signal')
                and classify(_previous_question(history, '')) == 'internet'):
            yield {'type': 'status', 'label': 'Повторно проверяю данные профиля…'}
            diagnosis = self._diagnose(await get_profile())
            if diagnosis.reason != 'all_clear':
                yield diagnosis.event()
            else:
                yield _handoff(_previous_question(history, message),
                               diagnosis.checked + ['проверка APN предложена абоненту'],
                               intent='internet', summary='Проблема с интернетом сохраняется; '
                               'абоненту предложена проверка APN.')
            return

        route = _ROUTES.get(classified_intent, local)
        result = None
        if classified_intent is None and is_unexplained_fragment(message):
            yield _clarify(rephrase=True)
            return
        if self.model.available and classified_intent is None:
            try:
                result = await self.classifier.classify(message, history)
            except LLMError as exc:
                if exc.status_code is None:
                    logger.warning('Классификатор недоступен; используем резервные правила.')
                else:
                    logger.warning('Классификатор недоступен (HTTP %s); используем резервные правила.',
                                   exc.status_code)
            except Exception:
                logger.warning('Ошибка классификатора; используем резервные правила.')
        if classified_intent is None:
            topic = result['topic'] if result else None
            if topic == 'off_topic' or (not result and local == 'general' and _OFF_TOPIC.search(message)):
                yield {'type': 'message', 'text': 'Я помогаю с услугами Мотива. '
                                                   'Могу подсказать по связи, тарифу или списаниям.'}
                return
            if topic == 'unclear':
                yield _clarify(rephrase=True)
                return
            if result and result['intent']:
                classified_intent = result['intent']
                route = _ROUTES.get(classified_intent, 'handoff')
            elif known_unsupported_request(message):
                route = 'handoff'
            elif result or not has_support_terms(message):
                yield _clarify(rephrase=True)
                return

        if classified_intent == 'change_tariff' and tariff_advice(message):
            route = 'general'
        detail = clarification(classified_intent, message)
        if detail:
            yield detail
            return
        if classified_intent == 'payment_not_received' and requires_payment_review(message):
            route = 'handoff'
        if classified_intent == 'dispute_charge' and (refund or dispute):
            route = 'handoff'
        if (route == 'handoff' and classified_intent and local == 'general'
                and not (has_support_terms(message) or country)):
            yield _clarify(rephrase=True)
            return
        if route == 'handoff':
            yield {'type': 'status', 'label': 'Готовлю обращение оператору…'}
            subscriber = await get_profile()
            if classified_intent == 'change_tariff':
                yield {'type': 'message', 'text': 'Смену тарифа оформляет оператор. Передаю ему ваш запрос.'}
            handoff = _operator_handoff(subscriber, message, classified_intent, refund=refund, dispute=dispute)
            if classified_intent == 'payment_not_received' and self.model.available:
                try:
                    async with asyncio.timeout(5):
                        fields = await extract_fields(self.model, message)
                except (LLMError, TimeoutError):
                    logger.warning('Не удалось извлечь сведения о платеже.')
                else:
                    labels = {'amount': 'сумма', 'date': 'дата', 'service': 'услуга'}
                    details = [f'{label} — {fields[key]}' for key, label in labels.items() if fields[key] is not None]
                    if details:
                        handoff['summary'] += ' По словам абонента: ' + ', '.join(details) + '.'
            yield handoff
            return
        if route == 'internet':
            yield {'type': 'status', 'label': 'Проверяю причины по регламенту…'}
            yield self._diagnose(await get_profile()).event()
            return
        if route == 'charges':
            yield {'type': 'status', 'label': 'Проверяю детализацию списаний…'}
            yield charges_event(await get_profile())
            return
        if route == 'payment_status':
            yield {'type': 'status', 'label': 'Проверяю баланс и историю платежей…'}
            yield payment_status_event(await get_profile())
            return
        if route == 'account':
            yield {'type': 'status', 'label': 'Проверяю тариф, баланс и остатки…'}
            subscriber = await get_profile()
            if classified_intent == 'data_limit' and reports_exhaustion(message):
                named_units = (('мин', r'\bминут'), ('SMS', r'\b(?:смс|sms)\b'),
                               ('ГБ', r'\b(?:интернет|трафик|гигабайт|гб)'))
                units = [unit for unit, pattern in named_units if re.search(pattern, message, re.I)]
                unit = units[0] if units else 'ГБ'
                if len(units) > 1:
                    yield tariff_card(subscriber)
                elif unit == 'ГБ' and internet_volume(subscriber) == 0:
                    yield self._diagnose(subscriber).event()
                else:
                    yield package_status_event(subscriber, unit)
            else:
                yield tariff_card(subscriber)
            return
        if route in ('activate_service', 'deactivate_service'):
            yield {'type': 'status', 'label': 'Проверяю доступные услуги…'}
            action = 'activate' if route == 'activate_service' else 'deactivate'
            yield service_action_event(await get_profile(), message, action)
            return

        # Роуминг, настройки и прочие справочные вопросы: только факты из БЗ.
        yield {'type': 'status', 'label': 'Ищу в базе знаний…'}
        await get_profile()
        # Уточнение «А в Турции?» отдельно от истории плохо ищется в БЗ.
        query = message
        if country:
            query = f'роуминг {country} {roaming_subject(history, message)}'.strip()
        elif classified_intent == 'roaming' and 'роуминг' not in message.casefold():
            query = f'роуминг {message}'
        elif classified_intent == 'modem_settings' and 'apn' not in message.casefold():
            subject = 'режим модема раздача интернета' if 'раздач' in message.casefold() else 'настройки APN модема'
            query = f'{subject} {message}'
        elif classified_intent == 'no_signal':
            query = f'нет сотовой связи {message}'
        elif classified_intent == 'change_tariff':
            query = f'тарифы {message}'
        try:
            articles = _articles(await self.repository.kb_search(query))
        except StandError as exc:
            if exc.status in (401, 403):
                raise
            articles = []
        if country:
            articles = location_articles(articles, country)
        if classified_intent == 'modem_settings':
            articles = [article for article in articles if re.search(
                r'разда|модем|точк\w* доступа|apn', ' '.join(article.values()), re.I
            )]

        fallback = reference_fallback(classified_intent, message, country=country)
        if fallback is None:
            fallback = _handoff(message, ['профиль', 'база знаний'], intent=classified_intent,
                                summary='Не удалось подготовить проверенный ответ по базе знаний.')
        if not articles or not self.model.available:
            if not classified_intent or not (has_support_terms(message) or country):
                yield _clarify(rephrase=True)
            else:
                yield fallback
            return
        yield {'type': 'status', 'label': 'Готовлю и проверяю ответ…'}
        try:
            phrasing_question = f'{query}. Вопрос абонента: {message}' if country else query
            answer = await phrase(self.model, articles, phrasing_question)
        except Exception:
            logger.warning('Не удалось получить проверенный ответ модели.')
            yield fallback
            return
        yield {'type': 'message', 'text': answer}
