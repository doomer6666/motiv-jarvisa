"""Правила для явных запросов и резервной маршрутизации без модели."""
from __future__ import annotations

import re


def wants_refund(message: str) -> bool:
    text = message.casefold().replace('ё', 'е')
    return bool(re.search(r'вернут|верните|верни|возврат|возмест|компенсац', text)
                and re.search(r'деньг|платеж|пополн|списан|списал|услуг|тариф', text))


def mistaken_payment(message: str) -> bool:
    text = message.casefold().replace('ё', 'е')
    return wants_refund(text) and bool(re.search(r'ошибочн\w*\s+(?:платеж|пополн)', text))


def wants_dispute(message: str) -> bool:
    text = message.casefold().replace('ё', 'е')
    return bool(re.search(r'оспар|оспор|не\s+соглас', text)
                and re.search(r'спис|снят|денег|деньг|услуг|подписк|тариф', text))


def classify(message: str) -> str:
    text = ' '.join(message.casefold().replace('ё', 'е').split())
    if text.strip(' .!?') == 'оператор' or re.search(
            r'\b(?:позв\w*|соедин\w*|переда\w*|переключ\w*|нужен|хочу|можно|дайте|'
            r'связаться|поговорить|пообщаться)\b.{0,30}\b(?:оператор\w*|'
            r'жив(?:ой|ого|ым)\s+(?:сотрудник|человек)\w*)', text):
        return 'operator'
    if wants_refund(text):
        return 'refund'
    if wants_dispute(text):
        return 'dispute'
    negative = re.search(r'не\s+заработал|не\s+помог|не\s+работ|все\s+еще|по-прежнему', text)
    if re.search(r'\b(?:заработал\w*|спасибо|благодарю)\b', text) and len(text) < 100 and not negative:
        return 'resolved'

    internet = re.search(r'интернет|инет|соединени|передач\w*\s+данных|мобильн\w*\s+сет', text)
    problem = re.search(r'не\s+работ|не\s+заработал|\bнет\b|не\s+лов|плох|медлен|пропа|проблем|'
                        r'недоступ|не\s+подключ|не\s+груз|не\s+идет', text)
    charges = re.search(r'подписк|детализац|расход|затрат|платн\w*\s+услуг|списал|'
                        r'сняли|куда\s+(?:делись|ушли)\s+деньги|'
                        r'(?:почему|за что).{0,50}(?:спис|снят|деньг|трат)', text)
    service = re.search(r'услуг|опци|подписк|пакет|гб|интернет|гудк', text)
    if service and not (internet and problem):
        if re.search(r'отключ|деактив|выключ|убрат|убери|снимите|снимит', text):
            return 'deactivate_service'
        if re.search(r'подключ|активир|включ|докуп|добав|докин|дополн', text):
            return 'activate_service'

    # По регламенту роуминг и настройки модема важнее общей жалобы на интернет.
    if not charges and re.search(r'роуминг|за\s+границ|за\s+рубеж|в\s+турц|в\s+казахстан|'
                                 r'модем|роутер|раздач|настройк\w*\s+(?:apn|точк)', text):
        return 'general'
    if internet and problem:
        return 'internet'
    if charges:
        return 'charges'
    if internet and re.search(r'почему|провер|что\s+с', text):
        return 'internet'
    if re.search(r'тариф|баланс|остат|списан|спиш|абонплат|абонентск\w*\s+плат|'
                 r'гигабайт|гига|гб|\bgb\b|мегабайт|сколько|пакет|минут|\bsms\b|смс', text):
        return 'account'
    return 'general'
