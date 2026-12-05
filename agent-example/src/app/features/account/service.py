"""Объяснение списаний по платным услугам из детализации профиля."""
from __future__ import annotations

from decimal import Decimal

from src.app.shared.buttons import operator_button
from src.app.shared.profile import (balance_of, billing_of, connected_services, integer, number,
                                    rubles, service_button)


def _service_names(profile: dict) -> dict[int, str]:
    names: dict[int, str] = {}
    for item in connected_services(profile) or []:
        service_id = integer(item.get('id'))
        name = item.get('fullName') or item.get('name')
        if service_id is not None and isinstance(name, str) and name.strip():
            names[service_id] = name.strip()
    available = profile.get('available_services')
    if isinstance(available, list):
        for item in available:
            if not isinstance(item, dict):
                continue
            service_id = integer(item.get('id'))
            name = item.get('name')
            if service_id is not None and isinstance(name, str) and name.strip():
                names.setdefault(service_id, name.strip())
    return names


def charges_event(profile: dict) -> dict:
    """Карточка сумм по операциям fee с service_id, либо честное сообщение.

    Другие типы операций не выдаём за подписки; отсутствие детализации не
    трактуем как отсутствие списаний. Ничего не отключаем самостоятельно.
    """
    detail = profile.get('detalization')
    operations = detail.get('operations') if isinstance(detail, dict) else None
    if not isinstance(operations, list):
        return {'type': 'message',
                'text': 'Детализация списаний сейчас недоступна. Обратитесь к оператору.',
                'buttons': [operator_button()]}

    names = _service_names(profile)
    totals: dict[int, Decimal] = {}
    malformed = False
    for operation in operations:
        if not isinstance(operation, dict):
            malformed = True
            continue
        if str(operation.get('type', '')).casefold() != 'fee' or operation.get('service_id') is None:
            continue
        service_id = integer(operation.get('service_id'))
        price = number(operation.get('price'))
        if service_id is None or price is None:
            malformed = True
            continue
        if price == 0:
            continue
        # В зависимости от представления стенда цена может быть положительной
        # стоимостью или отрицательной проводкой списания.
        totals[service_id] = totals.get(service_id, Decimal('0')) + abs(price)
        for key in ('service_name', 'name', 'description'):
            value = operation.get(key)
            if service_id not in names and isinstance(value, str) and value.strip():
                names[service_id] = value.strip()
                break

    if malformed:
        # Неполный набор проводок не выдаём за полную детализацию.
        return {'type': 'message',
                'text': 'Не удалось полностью разобрать детализацию списаний. Обратитесь к оператору.',
                'buttons': [operator_button()]}
    if not totals:
        return {'type': 'message',
                'text': 'В доступной детализации не найдено списаний по платным услугам.',
                'buttons': [operator_button()]}

    rows, buttons = [], []
    for service_id, total in totals.items():
        name = names.get(service_id, f'Платная услуга (ID {service_id})')
        rows.append({'label': name, 'value': rubles(total)})
        button = service_button(profile, service_id, 'deactivate', name)
        if button:
            buttons.append(button)
    buttons.append(operator_button())
    return {'type': 'card', 'title': 'Списания по платным услугам за период детализации',
            'rows': rows, 'buttons': buttons}


def payment_status_event(profile: dict) -> dict:
    """Разобрать журнал и баланс, не отождествляя разные платежи."""
    payments = billing_of(profile).get('payment')
    balance = balance_of(profile)
    if not isinstance(payments, list) or any(not isinstance(payment, dict) for payment in payments):
        history = 'История платежей сейчас недоступна.'
    elif payments:
        history = ('В истории есть недавние пополнения. Сверьте дату и сумму в истории платежей '
                   'с чеком, чтобы проверить нужный платёж.')
    else:
        history = 'В доступной истории недавних пополнений нет.'
    text = f'Текущий баланс: {rubles(balance)}. {history}' if balance is not None else history
    text += (' Если нужного платежа нет, проверьте номер в чеке и подготовьте дату и сумму '
             'платежа для оператора.')
    return {'type': 'message', 'text': text, 'buttons': [operator_button()]}
