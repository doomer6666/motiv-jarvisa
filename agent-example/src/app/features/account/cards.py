"""Карточка тарифа, баланса, остатков и даты следующего списания."""
from __future__ import annotations

from src.app.shared.profile import (
    balance_of, billing_of, charge_date_of, decimal_text, is_gigabyte_unit, monthly_fee_of,
    number, resource_packs, rubles,
)


def _unit_kind(unit: object) -> tuple[str, str] | None:
    if not isinstance(unit, str):
        return None
    if is_gigabyte_unit(unit):
        return 'Интернет', 'ГБ'
    normalized = unit.strip().casefold().replace(' ', '')
    if normalized in ('мин', 'минута', 'минут', 'минуты', 'min'):
        return 'Минуты', 'мин'
    if normalized in ('sms', 'смс'):
        return 'SMS', 'SMS'
    return None


def _pack_value(pack: dict, unit: str) -> str:
    volume = number(pack.get('volume'))
    nominal = number(pack.get('nominal'))
    if volume is None or volume < 0:
        return 'Нет данных'
    text = decimal_text(volume)
    if nominal is not None and nominal >= 0:
        text += f' из {decimal_text(nominal)}'
    return f'{text} {unit}'


def tariff_card(profile: dict) -> dict:
    """Значения берутся только из billing и roaming; отсутствующие не угадываем."""
    billing = billing_of(profile)
    tariff = billing.get('tariff')
    plan = tariff.get('tariffPlan') if isinstance(tariff, dict) else None
    plan = plan if isinstance(plan, dict) else {}
    name = plan.get('name')
    name = name.strip() if isinstance(name, str) and name.strip() else 'Нет данных'
    balance, fee = balance_of(profile), monthly_fee_of(profile)
    charge_date = charge_date_of(profile)
    rows = [
        {'label': 'Тариф', 'value': name},
        {'label': 'Баланс', 'value': rubles(balance) if balance is not None else 'Нет данных'},
        {'label': 'Абонентская плата', 'value': rubles(fee) if fee is not None else 'Нет данных'},
        {'label': 'Следующее списание', 'value': charge_date or 'Нет данных'},
    ]
    packs = resource_packs(profile) or []
    for label, unit in (('Интернет', 'ГБ'), ('Минуты', 'мин'), ('SMS', 'SMS')):
        matching = [pack for pack in packs if _unit_kind(pack.get('unit_name')) == (label, unit)]
        if matching:
            rows.extend({'label': label, 'value': _pack_value(pack, unit)} for pack in matching)
        else:
            rows.append({'label': label, 'value': 'Нет данных'})
    return {'type': 'card', 'title': 'Тариф, баланс и остатки', 'rows': rows}


def package_status_event(profile: dict, unit: str) -> dict:
    packs = resource_packs(profile) or []
    volumes = [number(pack.get('volume')) for pack in packs
               if (kind := _unit_kind(pack.get('unit_name'))) and kind[1] == unit]
    if not volumes or any(volume is None or volume < 0 for volume in volumes):
        return {'type': 'message', 'text': f'Не удалось проверить остаток пакета ({unit}).'}

    text = f'По данным тарифа осталось {decimal_text(sum(volumes))} {unit}.'
    event = {'type': 'message', 'text': text}
    if unit == 'ГБ':
        event['text'] += ' Если интернет при этом не работает или стал медленным, могу проверить причину.'
        event['buttons'] = [{'kind': 'reply', 'label': 'Проверить интернет', 'text': 'Не работает интернет'}]
    return event
