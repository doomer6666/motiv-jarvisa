"""Предложение услуги без самостоятельного изменения данных на стенде."""
from __future__ import annotations

import re

from src.app.shared.buttons import operator_button
from src.app.shared.profile import flag, integer, number, rubles, service_button

_GENERIC = {'услуга', 'услугу', 'услуги', 'опция', 'опцию', 'пакет', 'подписка', 'подписку', 'и', 'для'}


def _tokens(text: str) -> set[str]:
    return set(re.findall(r'[a-zа-я0-9]+', text.casefold().replace('ё', 'е')))


def _matches(name: str, message: str) -> bool:
    words = lambda value: ' '.join(re.findall(r'[a-zа-я0-9]+', value.casefold().replace('ё', 'е')))
    if f' {words(name)} ' in f' {words(message)} ':
        return True
    wanted = _tokens(name) - _GENERIC
    # Слишком общее совпадение вроде одной буквы не выбирает услугу.
    distinctive = len(wanted) >= 2 or (len(wanted) == 1 and len(next(iter(wanted))) >= 5)
    return distinctive and wanted.issubset(_tokens(message))


def service_action_event(profile: dict, message: str, action: str) -> dict:
    """Код и условия берём только из available_services; выбор и SMS — во фронте."""
    services = profile.get('available_services')
    services = [item for item in services if isinstance(item, dict)] if isinstance(services, list) else []
    named = [item for item in services if isinstance(item.get('name'), str) and item['name'].strip()
             and integer(item.get('id')) is not None]
    matching = [item for item in named if _matches(item['name'], message)]
    verb = 'Подключить' if action == 'activate' else 'Отключить'

    if len(matching) == 1:
        item = matching[0]
        button = service_button(profile, integer(item['id']), action, item['name'])
        if button is None:
            return {'type': 'message', 'text': f'Действие с услугой «{item["name"]}» сейчас недоступно. '
                                               'Обратитесь к оператору.', 'buttons': [operator_button()]}
        price = number(item.get('price_rub'))
        conditions = item.get('conditions')
        if price is None or price < 0 or not isinstance(conditions, str) or not conditions.strip():
            return {'type': 'message', 'text': 'Нет полных данных о стоимости и условиях услуги. '
                                               'Обратитесь к оператору.', 'buttons': [operator_button()]}
        price_text = rubles(price)
        period = item.get('period')
        period_text = f', {period.strip()}' if isinstance(period, str) and period.strip() else ''
        condition_text = f' Условия: {conditions.strip()[:500]}'
        return {
            'type': 'message',
            'text': f'«{item["name"]}». Стоимость услуги: {price_text}{period_text}.{condition_text} '
                    'Для действия нажмите кнопку и подтвердите его кодом из SMS.',
            'buttons': [button, operator_button()],
        }

    permission = 'can_activate' if action == 'activate' else 'can_deactivate'
    candidates = matching if matching else named
    available = [item for item in candidates if flag(item.get(permission)) is True][:3]
    buttons = [{'kind': 'reply', 'label': f'{verb} «{item["name"]}»',
                'text': f'{verb} «{item["name"]}»'} for item in available]
    buttons.append(operator_button())
    return {'type': 'message', 'text': 'Уточните название услуги, которую нужно изменить.', 'buttons': buttons}
