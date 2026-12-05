"""Явные запросы и короткие уточнения в сценариях поддержки."""
from __future__ import annotations

import re

# Короткие запросы, для которых следующий шаг однозначен даже при сбое модели.
_BARE_TOPICS = {
    'нет связи': 'no_signal', 'нет сети': 'no_signal',
    'роуминг': 'roaming',
    'настройки и режим модема': 'modem_settings', 'режим модема': 'modem_settings',
    'исчерпан пакет': 'data_limit', 'пакет исчерпан': 'data_limit',
}
_QUESTIONS = {
    'no_signal': ('Что показывает телефон? Если сеть есть, уточните, что именно не работает.', [
        ('Нет сети', 'Телефон не находит сотовую сеть'),
        ('Не проходят звонки', 'Не проходят звонки'),
        ('Только интернет', 'Не работает мобильный интернет'),
    ]),
    'roaming': ('В какой стране вы планируете пользоваться связью?', []),
    'modem_settings': ('Что хотите настроить — раздачу с телефона или отдельный модем?', [
        ('Раздачу с телефона', 'Как настроить раздачу интернета с телефона?'),
        ('Отдельный модем', 'Как настроить отдельный USB-модем?'),
    ]),
}
_TARIFF_ACTION = re.compile(
    r'(?:я )?(?:(?:хочу|хотел бы|хотела бы|можно|как|прошу|помогите|пожалуйста) )*'
    r'(?:(?:по)?меня(?:ть|йте)|смени(?:ть|те)) (?:мой |текущий )?тариф(?: на .+)?'
    r'|(?:переведите(?: меня)?|хочу перейти) на (?:другой |новый )?тариф(?: .+)?'
)
_PACKAGE = (r'(?:интернет[- ])?пакет(?: (?:мобильного )?интернета| трафика| минут| смс| sms)?'
            r'|трафик|гигабайт\w*|гб|минуты|смс|sms')
_EXHAUSTED = re.compile(
    rf'\b(?:(?:{_PACKAGE}) (?:уже )?(?:исчерпан\w*|законч\w*|кончил\w*)|'
    rf'(?:исчерпан\w*|законч\w*|кончил\w*) (?:весь |все )?(?:{_PACKAGE}))\b'
)
_SIGNAL_GENERIC = re.compile(
    r'(?:почему |подскажите,? )?(?:у меня )?(?:(?:нет|пропала|пропадает) (?:сотовой |сотовая |мобильной |мобильная )?связ[ьи]|'
    r'(?:(?:сотовая |мобильная )?связь (?:не работает|пропала)|'
    r'не работает (?:сотовая |мобильная )?связь)|нет (?:сотовой |мобильной )?сети|пропала (?:сотовая |мобильная )?сеть)(?: сегодня| уже давно)?'
)
_SIGNAL_DETAIL = re.compile(
    r'\b(?:не (?:проходят|идут) звонки|звонки не (?:проходят|идут)|не могу (?:по)?звонить|'
    r'(?:телефон )?не (?:находит|ловит|видит) (?:сотовую |мобильную )?сеть|'
    r'не видит (?:сим\w*|sim\w*)(?:[- ]карт\w*)?|только sos|(?:пишет|показывает) нет сети|нет сигнала (?:сотовой |мобильной )?сети)\b'
)
_NET = r'(?:интернет|инет|мобильн\w* данн)\w*'
_SLOW = r'(?:лага|тормоз|тупит|медлен|завис|еле груз|долго груз)\w*'
_SLOW_INTERNET = re.compile(rf'\b(?:{_NET}[^.!?]{{0,22}}\b{_SLOW}|{_SLOW}[^.!?]{{0,22}}\b{_NET})')
_ROAMING = re.compile(r'роуминг|за границ|за рубеж|в зарубежн')
_MODEM = re.compile(r'\b(?:модем\w*|роутер\w*|разда(?:ч|ть|ю)\w*|apn|точк\w* доступа)\b')

# Только географическая форма короткого уточнения. Контекст проверяется отдельно.
_PLACE = r'[а-яa-z]+(?:[- ][а-яa-z]+){0,3}'
_LOCATION = re.compile(rf'(?:а )?(?:в|во|на) ({_PLACE})', re.I)


# Используются при сбое модели и для подтверждения запроса с неизвестным классом.
_SUPPORT_TERMS = re.compile(
    r'\b(?:мотив|интернет|инет|баланс|тариф|роуминг|модем|раздача|apn|сим|sim|esim|'
    r'симк|смс|sms|гигабайт|гб|абонплат|абонентск|подписк|платеж|пополн|списа|'
    r'телефон|связь|связи|звон|услуг|пакет|опци|плата|номер|зачисл)\w*'
)
_UNSUPPORTED_REQUEST = re.compile(
    r'перенос\w* номер|перенес\w* номер|перенести .{0,35}номер|'
    r'переход с номера|друг\w* оператор\w*|ошибочн\w* .{0,30}(?:перев|плат|попол)|'
    r'паспортн\w* данн|переоформ\w*|\besim\b|к[эе]шб[эе]к|'
    r'добав\w* номер|пополн\w* друг\w* номер|баланс предыдущего владельца'
)
_MISSING_PAYMENT = re.compile(
    r'не (?:зачисл|поступ|дош)\w*|деньги (?:так и )?не (?:приш|отобража)\w*|'
    r'денег на номере нет|в истории платежей пусто'
)


def has_support_terms(message: str) -> bool:
    return bool(_SUPPORT_TERMS.search(normalized(message)))


def known_unsupported_request(message: str) -> bool:
    return bool(_UNSUPPORTED_REQUEST.search(normalized(message)))


def is_unexplained_fragment(message: str) -> bool:
    return len(normalized(message).split()) <= 1 and not has_support_terms(message)


def requires_payment_review(message: str) -> bool:
    return bool(re.search(r'зачисл\w* .*вручную|коррекц\w* баланс|скорректир\w* баланс|баланс скорректир',
                          normalized(message)))


def normalized(message: str) -> str:
    return ' '.join(message.casefold().replace('ё', 'е').strip(' .!?,').split())


def clarification(intent: str | None, message: str) -> dict | None:
    text = normalized(message)
    if intent not in _QUESTIONS:
        return None
    if _BARE_TOPICS.get(text) != intent and not (intent == 'no_signal' and _SIGNAL_GENERIC.fullmatch(text)):
        return None
    question, replies = _QUESTIONS[intent]
    return {'type': 'message', 'text': question, 'buttons': [
        {'kind': 'reply', 'label': label, 'text': text} for label, text in replies
    ]}


def is_topic_clarification(event: dict) -> bool:
    return event.get('type') == 'message' and any(
        event.get('text') == question for question, _ in _QUESTIONS.values())


def country_followup(message: str, history: list[dict]) -> str | None:
    text = normalized(message)
    if re.search(r'погод|фильм|баланс|тариф|списан|оператор|модем', text):
        return None
    # Например «Сколько стоит интернет в роуминге в Южной Корее?».
    if _ROAMING.search(text):
        place = re.search(rf'\bроуминг\w* (?:в|во|на) ({_PLACE})$', text)
        return place[1] if place else None

    previous = next((h['content'] for h in reversed(history) if h['role'] == 'user'), '')
    assistant = next((h['content'] for h in reversed(history) if h['role'] == 'assistant'), '')
    asked_country = assistant == _QUESTIONS['roaming'][0]
    if not (_ROAMING.search(normalized(previous)) or asked_country):
        return None
    place = _LOCATION.fullmatch(text)
    if place:
        return place[1]
    if (asked_country and re.fullmatch(_PLACE, text)
            and not has_support_terms(text)
            and text not in {'спасибо', 'привет', 'нет', 'да', 'помогите'}):
        return text
    return None


def explicit_intent(message: str, local: str, country: str | None) -> str | None:
    text = normalized(message)
    if _TARIFF_ACTION.fullmatch(text) or ('тариф' in text and tariff_advice(text)):
        return 'change_tariff'
    if country:
        return 'roaming'
    if local == 'charges' and re.search(r'погод|фильм|рецепт', text):
        return 'dispute_charge'
    if local in ('general', 'internet') and _ROAMING.search(text):
        return 'roaming'
    if local in ('general', 'internet') and _MODEM.search(text):
        return 'modem_settings'
    if _SIGNAL_GENERIC.fullmatch(text) or _SIGNAL_DETAIL.search(text):
        return 'no_signal'
    if local in ('general', 'internet', 'account') and _SLOW_INTERNET.search(text):
        return 'slow_internet'
    if not known_unsupported_request(text) and _MISSING_PAYMENT.search(text) and re.search(
            r'платеж|попол|оплат|деньг|денег', text):
        return 'payment_not_received'
    if local == 'account' and _EXHAUSTED.search(text):
        return 'data_limit'
    return _BARE_TOPICS.get(text)


def tariff_advice(message: str) -> bool:
    return bool(re.search(r'(?:подобра(?:ть|ли)|подберите|посоветуйте|сравни\w*) [^.!?]{0,20}тариф'
                          r'|какие тарифы|какой тариф (?:выгоднее|дешевле|подключить|выбрать)'
                          r'|какие (?:у вас есть )?варианты|варианты подешевле', message, re.I))


def roaming_subject(history: list[dict], message: str) -> str:
    previous = next((h['content'] for h in reversed(history) if h['role'] == 'user'), '')
    topics = ((r'интернет|трафик', 'интернет'), (r'звон', 'звонки'),
              (r'смс|sms', 'SMS'), (r'стои|цен', 'стоимость'))
    subject = message if _ROAMING.search(normalized(message)) else f'{previous} {message}'
    return ' '.join(name for pattern, name in topics if re.search(pattern, subject, re.I))


def reports_exhaustion(message: str) -> bool:
    return bool(_EXHAUSTED.search(normalized(message)))


def location_articles(articles: list[dict], place: str) -> list[dict]:
    # Совпадение падежных форм (Турции/Турция, Казахстане/Казахстан).
    def stem(word: str) -> str:
        return re.sub(r'(?:ия|ии|ию|ие|ая|ой|ую|ые|ых|ах|е|а|у|ы)$', '', word.casefold())
    wanted = {stem(w) for w in re.findall(r'[а-яёa-z]+', place, re.I)}
    return [article for article in articles if wanted.issubset({
        stem(w) for w in re.findall(r'[а-яёa-z]+', ' '.join(article.values()), re.I)
    })]
