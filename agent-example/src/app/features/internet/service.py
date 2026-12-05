"""Диагностика интернета: проверки строго по приоритету."""
from __future__ import annotations

from decimal import Decimal

from src.app.shared.buttons import operator_button
from src.app.shared.profile import (
    available_service, balance_of, charge_date_of, connected_services, flag, integer, internet_volume,
    monthly_fee_of, number, roaming_of, rubles, service_button, service_ids,
)
from .diagnosis import Diagnosis, incomplete, topup_result, valid_verification_url


def diagnose_internet(profile: dict, *, verification_url: str | None = None,
                      whitelist_url: str | None = None) -> Diagnosis:
    """Вернуть причину, цифры из профиля/расчёта, текст-шаблон и кнопки.

    Идентификатор абонента нигде не используется. Если данных для одной из
    более ранних проверок нет, нельзя уверенно выбрать более позднюю причину.
    """
    if not isinstance(profile, dict):
        return incomplete([])
    checked: list[str] = []

    # 1. Белые списки / региональные ограничения.
    restriction = flag(profile.get('regional_restriction'))
    if restriction is None:
        return incomplete(checked)
    checked.append('региональные ограничения')
    if restriction:
        buttons = []
        url = valid_verification_url(whitelist_url or 'https://whitelist.motivtelecom.ru/')
        if url:
            buttons.append({'kind': 'link', 'label': 'Разрешённые сервисы', 'url': url})
        buttons.append(operator_button())
        return Diagnosis(
            'regional_restriction', {'regional_restriction': True},
            'В вашем регионе действуют ограничения доступа к интернету — «белые списки». '
            'Доступны только разрешённые ресурсы. Срок снятия ограничений неизвестен. '
            'Если нужна помощь, обратитесь к оператору.', buttons, checked.copy(),
        )

    # 2. Охлаждение SIM. Снять его можно проверкой, не кнопкой услуги.
    services = connected_services(profile)
    if services is None:
        return incomplete(checked)
    active_ids = service_ids(services)
    checked.append('период охлаждения SIM')
    cooling_ids = active_ids & {2207, 2208}
    if cooling_ids:
        buttons = []
        url = valid_verification_url(verification_url)
        if url:
            buttons.append({'kind': 'link', 'label': 'Пройти проверку', 'url': url})
        buttons.append(operator_button())
        instruction = ('Нажмите «Пройти проверку» и самостоятельно пройдите капчу.'
                       if url else 'Ссылка для проверки сейчас недоступна. Оператор подскажет, как её пройти.')
        return Diagnosis(
            'sim_cooling', {'service_ids': sorted(cooling_ids)},
            'На SIM действует период охлаждения, поэтому интернет ограничен. ' + instruction,
            buttons, checked.copy(),
        )

    # 3. Абонплата не списана только при status_id == 3 И нулевом остатке ГБ.
    # Отсутствие status_id по документации — норма. Учитываем все пакеты в ГБ.
    roaming = roaming_of(profile)
    raw_status = roaming.get('status_id')
    status = integer(raw_status) if raw_status is not None else None
    if raw_status is not None and status is None:
        return incomplete(checked)
    checked.append('статус списания абонплаты')
    volume = internet_volume(profile)
    if volume is None:
        return incomplete(checked)
    checked.append('остаток интернет-пакетов')
    if status == 3 and volume == 0:
        balance, fee = balance_of(profile), monthly_fee_of(profile)
        if balance is None or fee is None:
            return Diagnosis(
                'subscription_fee', {},
                'Абонентская плата не списана. Не хватает данных для расчёта пополнения. '
                'Обратитесь к оператору.', [operator_button()], checked.copy(),
            )
        amount = fee - balance + Decimal('0.01')
        return topup_result(profile, 'subscription_fee', balance, amount, checked, fee)

    # 4. Пакет интернета исчерпан без признака несписанной абонплаты.
    if volume == 0:
        buttons = [button for button in (
            service_button(profile, 1740, 'activate', 'дополнительный интернет-пакет'),
            service_button(profile, 1249, 'activate', 'досрочная перезагрузка тарифа'),
        ) if button is not None]
        buttons.append(operator_button())
        facts = {'internet_gb': volume}
        text = 'Пакет интернета исчерпан: осталось 0 ГБ. Скорость снижена до обновления пакета'
        charge_date = charge_date_of(profile)
        if charge_date:
            facts['charge_date'] = charge_date
            text += f' (плановая дата списания — {charge_date}).'
        else:
            text += '. Дата следующего списания неизвестна.'
        options = [b['label'] for b in buttons if b['kind'] == 'service']
        if options:
            text += ' Доступные действия: ' + ', '.join(options) + '.'
        package = available_service(profile, 1740, 'activate')
        price = number(package.get('price_rub')) if package else None
        if price is not None and price >= 0:
            facts['package_price_rub'] = price
            text += f' Стоимость дополнительного пакета: {rubles(price)}.'
        return Diagnosis('data_exhausted', facts, text, buttons, checked.copy())

    # 5. Минусовой баланс: закрыть минус и оставить запас 10 ₽.
    balance = balance_of(profile)
    if balance is None:
        return incomplete(checked)
    checked.append('баланс')
    if balance < 0:
        amount = -balance + Decimal('10')
        return topup_result(profile, 'negative_balance', balance, amount, checked)

    # 6. Отсутствует необходимая услуга мобильного интернета.
    checked.append('услуга «Мобильный интернет»')
    if 1244 not in active_ids:
        button = service_button(profile, 1244, 'activate', 'Мобильный интернет')
        buttons = ([button] if button else []) + [operator_button()]
        return Diagnosis(
            'mobile_internet_missing', {'mobile_internet_connected': False},
            'Услуга «Мобильный интернет» не подключена или заблокирована. '
            'Если подключение доступно, включите её через приложение.',
            buttons, checked.copy(),
        )

    # 7. Услуга «Доступный интернет».
    checked.append('услуга «Доступный интернет»')
    if 2027 in active_ids:
        button = service_button(profile, 2027, 'deactivate', 'Доступный интернет')
        buttons = ([button] if button else []) + [operator_button()]
        instruction = ('Можете отключить услугу по кнопке ниже. Код из SMS вводите сами.'
                       if button else 'Отключение через приложение недоступно. Помочь может оператор.')
        return Diagnosis(
            'accessible_internet', {'service_id': 2027},
            'Подключена услуга «Доступный интернет»: работают только Госуслуги и ВКонтакте. ' + instruction,
            buttons, checked.copy(),
        )

    # 8. Данные в норме: сначала попросить проверить APN, затем оператор.
    return Diagnosis(
        'all_clear', {'balance_rub': balance, 'internet_gb': volume},
        'По данным профиля явных причин не обнаружено. Проверьте настройки точки доступа APN '
        'и перезагрузите телефон. Если интернет всё ещё не работает, обратитесь к оператору.',
        [
            {'kind': 'reply', 'label': 'Заработало', 'text': 'Интернет заработал'},
            {'kind': 'reply', 'label': 'Не помогло — оператор',
             'text': 'Не помогло, соедините меня с оператором'},
        ], checked.copy(),
    )
