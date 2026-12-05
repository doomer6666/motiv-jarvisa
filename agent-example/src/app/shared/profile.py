"""Небольшие общие функции для чтения документированных полей профиля.

Отсутствующее или повреждённое число не превращаем в ноль: это важно для
диагностики и расчётов. Денежная арифметика выполняется через Decimal.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


def number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (str, int, float, Decimal)):
        return None
    text = str(value).strip().replace('\u00a0', '').replace('\u202f', '').replace(' ', '')
    text = text.replace(',', '.')
    try:
        result = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def integer(value: Any) -> int | None:
    n = number(value)
    if n is None or n != n.to_integral_value():
        return None
    return int(n)


def flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        if value.strip().lower() in ('true', '1'):
            return True
        if value.strip().lower() in ('false', '0'):
            return False
    return None


def decimal_text(value: Decimal) -> str:
    text = format(value, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('-0', ''):
        text = '0'
    return text.replace('.', ',')


def money_text(value: Decimal) -> str:
    # Профиль обычно содержит копейки. Не округляем неизвестную точность.
    if value.as_tuple().exponent >= -2:
        return f'{value:.2f}'.replace('.', ',')
    return decimal_text(value)


def rubles(value: Decimal) -> str:
    return f'{money_text(value)} ₽'


def billing_of(profile: dict) -> dict:
    value = profile.get('billing')
    return value if isinstance(value, dict) else {}


def roaming_of(profile: dict) -> dict:
    value = profile.get('roaming')
    return value if isinstance(value, dict) else {}


def balance_of(profile: dict) -> Decimal | None:
    balances = billing_of(profile).get('balance')
    if not isinstance(balances, list) or not balances:
        return None
    total = Decimal('0')
    for item in balances:
        if not isinstance(item, dict):
            return None
        amount = number(item.get('sum'))
        if amount is None:
            return None
        total += amount
    return total


def _date_text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        if len(value) == 10 and value[2:3] == '.' and value[5:6] == '.':
            return datetime.strptime(value, '%d.%m.%Y').strftime('%d.%m.%Y')
        return date.fromisoformat(value[:10]).strftime('%d.%m.%Y')
    except ValueError:
        return None


def charge_date_of(profile: dict) -> str | None:
    tariff = billing_of(profile).get('tariff')
    plan = tariff.get('tariffPlan') if isinstance(tariff, dict) else None
    plan = plan if isinstance(plan, dict) else {}
    return _date_text(plan.get('nextChargeDate')) or _date_text(roaming_of(profile).get('charge_date'))


def monthly_fee_of(profile: dict) -> Decimal | None:
    tariff = roaming_of(profile).get('tariff')
    constructor = tariff.get('constructor') if isinstance(tariff, dict) else None
    value = number(constructor.get('abon')) if isinstance(constructor, dict) else None
    return value if value is not None and value >= 0 else None


def connected_services(profile: dict) -> list[dict] | None:
    """Вернуть подключённые услуги из обоих документированных списков.

    None означает, что нельзя надёжно утверждать, что какой-либо услуги нет.
    Заблокированные услуги не считаются активными.
    """
    billing = billing_of(profile)
    container = billing.get('services')
    if isinstance(container, dict):
        main = container.get('service')
        nested_own = container.get('ownTariffService')
    elif isinstance(container, list):
        main, nested_own = container, None
    else:
        return None
    if not isinstance(main, list):
        return None

    all_services = list(main)
    for own in (billing.get('ownTariffService'), nested_own):
        if own is None:
            continue
        if isinstance(own, dict):
            own = own.get('service')
        if not isinstance(own, list):
            return None
        all_services.extend(own)

    active = []
    for service in all_services:
        if not isinstance(service, dict) or integer(service.get('id')) is None:
            return None
        blocked_raw = service.get('is_blocked', False)
        blocked = flag(blocked_raw)
        if blocked is None:
            return None
        if not blocked:
            active.append(service)
    return active


def service_ids(services: list[dict]) -> set[int]:
    return {integer(service['id']) for service in services}


def available_service(profile: dict, service_id: int, action: str) -> dict | None:
    """Кнопка возможна только когда стенд прямо разрешает это действие."""
    services = profile.get('available_services')
    if not isinstance(services, list):
        return None
    key = {'activate': 'can_activate', 'deactivate': 'can_deactivate'}.get(action)
    if key is None:
        return None
    for service in services:
        if (isinstance(service, dict) and integer(service.get('id')) == service_id
                and flag(service.get(key)) is True):
            return service
    return None


def service_button(profile: dict, service_id: int, action: str,
                   fallback_name: str) -> dict | None:
    service = available_service(profile, service_id, action)
    if service is None:
        return None
    name = service.get('name')
    name = name.strip() if isinstance(name, str) and name.strip() else fallback_name
    verb = 'Подключить' if action == 'activate' else 'Отключить'
    return {'kind': 'service', 'label': f'{verb} «{name}»',
            'service_id': service_id, 'action': action}


def resource_packs(profile: dict) -> list[dict] | None:
    packs = billing_of(profile).get('resourcePack')
    if not isinstance(packs, list) or any(not isinstance(p, dict) for p in packs):
        return None
    return packs


def is_gigabyte_unit(unit: Any) -> bool:
    if not isinstance(unit, str):
        return False
    unit = unit.strip().casefold().replace(' ', '')
    return unit in ('гб', 'gb', 'гбайт', 'гигабайт', 'гигабайты')


def internet_volume(profile: dict) -> Decimal | None:
    packs = resource_packs(profile)
    if packs is None:
        return None
    matching = [pack for pack in packs if is_gigabyte_unit(pack.get('unit_name'))]
    if not matching:
        return None
    amounts = [number(pack.get('volume')) for pack in matching]
    if any(amount is None or amount < 0 for amount in amounts):
        return None
    return sum(amounts, Decimal('0'))
