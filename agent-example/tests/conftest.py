"""Синтетические профили по публичному описанию 13 абонентов.

Это не выгрузка реального стенда. Живые проверки — test_live_stand.py и
фронтенд-тесты входа — запускаются отдельно, когда доступны доступы команды.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def profiles():
    base = {
        'owner': {'msisdn': '9000000008', 'full_name': 'Тестовый абонент'},
        'regional_restriction': False,
        'billing': {
            'tariff': {'tariffPlan': {'name': 'Тестовый', 'nextChargeDate': '17.12.2026'}},
            'balance': [{'sum': '100.50'}, {'sum': '19.50'}],
            'services': {'service': [{'id': 1244, 'fullName': 'Мобильный интернет', 'is_blocked': False}]},
            'ownTariffService': [],
            'resourcePack': [
                {'unit_name': 'Гб', 'volume': '4.5', 'nominal': '10'},
                {'unit_name': 'Мин', 'volume': 120, 'nominal': 300},
                {'unit_name': 'SMS', 'volume': 7, 'nominal': 50},
            ],
        },
        'roaming': {'tariff': {'constructor': {'abon': '313.00'}}, 'charge_date': '2026-12-17'},
        'available_services': [
            {'id': 1740, 'name': 'Пакет 3 ГБ', 'price_rub': 230, 'is_active': False,
             'can_activate': True, 'can_deactivate': False},
            {'id': 1249, 'name': 'Досрочная перезагрузка тарифа', 'price_rub': 313,
             'is_active': False, 'can_activate': True, 'can_deactivate': False},
            {'id': 1244, 'name': 'Мобильный интернет', 'is_active': True,
             'can_activate': False, 'can_deactivate': True},
            {'id': 2027, 'name': 'Доступный интернет', 'is_active': False,
             'can_activate': True, 'can_deactivate': False},
        ],
        'payment_limit': {'limit_rub': 15000, 'left_rub': 15000, 'topped_up_rub': 0},
        'detalization': {'categories': [], 'operations': []},
    }
    result = {}
    for i in range(1, 12):
        msisdn = f'90000000{i:02d}'
        result[msisdn] = copy.deepcopy(base)
        result[msisdn]['owner']['msisdn'] = msisdn

    result['9000000001']['regional_restriction'] = True
    result['9000000002']['billing']['services']['service'].append({'id': 2207, 'is_blocked': False})
    result['9000000003']['billing']['resourcePack'][0]['volume'] = 0
    result['9000000003']['roaming']['status_id'] = 3
    result['9000000004']['billing']['resourcePack'][0]['volume'] = 0
    result['9000000005']['billing']['balance'] = [{'sum': '-20.10'}, {'sum': '-22.24'}]
    result['9000000006']['billing']['services']['service'] = []
    result['9000000006']['available_services'][2].update(is_active=False, can_activate=True)
    result['9000000007']['billing']['services']['service'].append({'id': 2027, 'is_blocked': False})
    result['9000000007']['available_services'][3].update(is_active=True, can_deactivate=True)
    # У девятого две причины, баланс проверяется раньше отсутствия услуги 1244.
    result['9000000009']['billing']['balance'] = [{'sum': '-15.00'}]
    result['9000000009']['billing']['services']['service'] = []
    result['9000000009']['available_services'][2].update(is_active=False, can_activate=True)
    # У десятого охлаждение проверяется раньше исчерпанного пакета.
    result['9000000010']['billing']['services']['service'].append({'id': 2208, 'is_blocked': False})
    result['9000000010']['billing']['resourcePack'][0]['volume'] = 0
    subscriber = result['9000000011']
    subscriber['billing']['services']['service'].extend([
        {'id': 7101, 'fullName': 'Подписка А', 'is_blocked': False},
        {'id': 7102, 'fullName': 'Подписка Б', 'is_blocked': False},
    ])
    subscriber['available_services'].extend([
        {'id': 7101, 'name': 'Подписка А', 'is_active': True,
         'can_activate': False, 'can_deactivate': True},
        {'id': 7102, 'name': 'Подписка Б', 'is_active': True,
         'can_activate': False, 'can_deactivate': False},
    ])
    subscriber['detalization']['operations'] = [
        {'type': 'fee', 'price': '12.50', 'service_id': 7101},
        {'type': 'fee', 'price': '12.50', 'service_id': 7101},
        {'type': 'fee', 'price': '8.00', 'service_id': 7102},
        {'type': 'call', 'price': '3.00'},
        {'type': 'fee', 'price': '313.00'},  # абонплата, не подписка
    ]
    return result
