"""Результат диагностики и шаблоны пополнения."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

from src.app.shared.buttons import operator_button
from src.app.shared.profile import number, rubles


@dataclass
class Diagnosis:
    reason: str
    facts: dict[str, Any]
    text: str
    buttons: list[dict]
    checked: list[str]

    def event(self) -> dict:
        return {'type': 'message', 'text': self.text, 'buttons': self.buttons}


def incomplete(checked: list[str]) -> Diagnosis:
    return Diagnosis(
        'insufficient_data', {},
        'Не удалось полностью проверить данные профиля. Обратитесь к оператору.',
        [operator_button()], checked.copy(),
    )


def valid_verification_url(url: str | None) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urlparse(url)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password:
            return url
    except ValueError:
        pass
    return None


def _payment_available(profile: dict, amount: Decimal) -> tuple[bool, str | None]:
    """У стенда минимум 1 ₽ и не более двух знаков после запятой."""
    try:
        if amount < Decimal('1') or amount.quantize(Decimal('0.01')) != amount:
            return False, 'invalid_amount'
    except InvalidOperation:
        return False, 'invalid_amount'
    limit = profile.get('payment_limit')
    if isinstance(limit, dict) and 'left_rub' in limit:
        left = number(limit['left_rub'])
        if left is None:
            return False, 'unknown_limit'
        if amount > left:
            return False, 'limit'
    return True, None


def _topup_button(amount: Decimal) -> dict:
    return {'kind': 'topup', 'label': f'Пополнить на {rubles(amount)}',
            'amount': float(amount)}


def topup_result(profile: dict, reason: str, balance: Decimal, amount: Decimal,
                  checked: list[str], fee: Decimal | None = None) -> Diagnosis:
    facts: dict[str, Any] = {'balance_rub': balance, 'topup_rub': amount}
    if fee is not None:
        facts['subscription_fee_rub'] = fee
        intro = (f'Абонентская плата не списана. Баланс: {rubles(balance)}, '
                 f'абонплата: {rubles(fee)}.')
    else:
        intro = f'Баланс отрицательный: {rubles(balance)}.'
    available, problem = _payment_available(profile, amount)
    if available:
        text = f'{intro} Пополните баланс на {rubles(amount)}.'
        if fee is not None:
            text += (' После оплаты абонплата спишется автоматически, если средств будет достаточно. '
                     'Затем включите и выключите авиарежим.')
        return Diagnosis(reason, facts, text, [_topup_button(amount), operator_button()], checked.copy())
    if problem == 'limit':
        limit = profile.get('payment_limit', {})
        facts['payment_left_rub'] = number(limit.get('left_rub'))
        text = f'{intro} Требуемая сумма {rubles(amount)} превышает доступный лимит пополнения. Обратитесь к оператору.'
    elif amount > 0 and amount < Decimal('1'):
        text = (f'{intro} Расчётная сумма пополнения — {rubles(amount)}; '
                'она меньше минимальной суммы платежа. Обратитесь к оператору.')
    else:
        text = f'{intro} По этим данным нельзя предложить корректную сумму платежа. Обратитесь к оператору.'
    return Diagnosis(reason, facts, text, [operator_button()], checked.copy())
