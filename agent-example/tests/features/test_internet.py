from decimal import Decimal

import pytest

from src.app.features.internet.service import diagnose_internet


@pytest.mark.parametrize(('msisdn', 'reason'), [
    ('9000000001', 'regional_restriction'),
    ('9000000002', 'sim_cooling'),
    ('9000000003', 'subscription_fee'),
    ('9000000004', 'data_exhausted'),
    ('9000000005', 'negative_balance'),
    ('9000000006', 'mobile_internet_missing'),
    ('9000000007', 'accessible_internet'),
    ('9000000008', 'all_clear'),
    ('9000000009', 'negative_balance'),
    ('9000000010', 'sim_cooling'),
])
def test_subscribers_first_matching_reason(profiles, msisdn, reason):
    result = diagnose_internet(profiles[msisdn])
    assert result.reason == reason
    assert result.text and result.buttons
    assert all(button['kind'] in {'link', 'service', 'topup', 'reply'} for button in result.buttons)


def test_diagnosis_uses_data_not_phone_number(profiles):
    profile = profiles['9000000005']
    profile['owner']['msisdn'] = '9119999999'
    assert diagnose_internet(profile).reason == 'negative_balance'
    del profile['owner']
    assert diagnose_internet(profile).reason == 'negative_balance'


def test_subscription_topup_is_exact_and_balance_is_sum(profiles):
    result = diagnose_internet(profiles['9000000003'])
    assert result.facts == {
        'balance_rub': Decimal('120.00'),
        'subscription_fee_rub': Decimal('313.00'),
        'topup_rub': Decimal('193.01'),
    }
    button = next(b for b in result.buttons if b['kind'] == 'topup')
    assert button['amount'] == 193.01
    assert '193,01 ₽' in result.text


def test_negative_balance_topup_is_exact(profiles):
    result = diagnose_internet(profiles['9000000005'])
    assert result.facts['balance_rub'] == Decimal('-42.34')
    assert result.facts['topup_rub'] == Decimal('52.34')
    assert result.buttons[0]['amount'] == 52.34


def test_first_of_many_simultaneous_causes(profiles):
    profile = profiles['9000000001']
    profile['billing']['services']['service'] = [{'id': 2207, 'is_blocked': False}]
    profile['billing']['resourcePack'][0]['volume'] = 0
    profile['roaming']['status_id'] = 3
    profile['billing']['balance'] = [{'sum': '-10'}]
    assert diagnose_internet(profile).reason == 'regional_restriction'


@pytest.mark.parametrize(('earlier', 'later'), [
    (earlier, later) for earlier in range(1, 8) for later in range(earlier + 1, 8)
])
def test_priority_for_every_pair_of_causes(profiles, earlier, later):
    profile = profiles['9000000008']
    reasons = {1: 'regional_restriction', 2: 'sim_cooling', 3: 'subscription_fee',
               4: 'data_exhausted', 5: 'negative_balance', 6: 'mobile_internet_missing',
               7: 'accessible_internet'}

    def trigger(index):
        if index == 1:
            profile['regional_restriction'] = True
        elif index == 2:
            profile['billing']['services']['service'].append({'id': 2207, 'is_blocked': False})
        elif index == 3:
            profile['roaming']['status_id'] = 3
            profile['billing']['resourcePack'][0]['volume'] = 0
        elif index == 4:
            profile['billing']['resourcePack'][0]['volume'] = 0
        elif index == 5:
            profile['billing']['balance'] = [{'sum': '-10'}]
        elif index == 6:
            services = profile['billing']['services']['service']
            profile['billing']['services']['service'] = [service for service in services if service['id'] != 1244]
        elif index == 7:
            profile['billing']['services']['service'].append({'id': 2027, 'is_blocked': False})

    trigger(earlier)
    trigger(later)
    assert diagnose_internet(profile).reason == reasons[earlier]


def test_each_button_needs_stand_permission(profiles):
    exhausted = profiles['9000000004']
    exhausted['available_services'][0]['can_activate'] = False
    result = diagnose_internet(exhausted)
    assert [b['service_id'] for b in result.buttons if b['kind'] == 'service'] == [1249]
    missing = profiles['9000000006']
    missing['available_services'][2]['can_activate'] = False
    assert all(b['kind'] != 'service' for b in diagnose_internet(missing).buttons)
    accessible = profiles['9000000007']
    button = next(b for b in diagnose_internet(accessible).buttons if b['kind'] == 'service')
    assert (button['service_id'], button['action']) == (2027, 'deactivate')


def test_blocked_services_and_own_tariff_service(profiles):
    profile = profiles['9000000008']
    profile['billing']['services']['service'].append({'id': 2207, 'is_blocked': True})
    assert diagnose_internet(profile).reason == 'all_clear'
    profile['billing']['services']['service'][0]['is_blocked'] = True
    assert diagnose_internet(profile).reason == 'mobile_internet_missing'
    profile['billing']['ownTariffService'] = [{'id': 1244, 'is_blocked': False}]
    assert diagnose_internet(profile).reason == 'all_clear'


def test_cooling_link_only_when_explicit_https_url(profiles):
    profile = profiles['9000000002']
    assert all(b['kind'] != 'link' for b in diagnose_internet(profile).buttons)
    assert all(b['kind'] != 'link' for b in diagnose_internet(profile, verification_url='http://bad.test').buttons)
    result = diagnose_internet(profile, verification_url='https://check.example/identity')
    assert result.buttons[0] == {'kind': 'link', 'label': 'Пройти проверку',
                                 'url': 'https://check.example/identity'}


def test_unavailable_or_invalid_data_never_reported_as_normal(profiles):
    profile = profiles['9000000008']
    del profile['regional_restriction']
    assert diagnose_internet(profile).reason == 'insufficient_data'
    profile['regional_restriction'] = False
    del profile['billing']['services']
    assert diagnose_internet(profile).reason == 'insufficient_data'
    profile['billing']['services'] = {'service': [{'id': 1244}]}
    profile['billing']['resourcePack'][0]['volume'] = None
    assert diagnose_internet(profile).reason == 'insufficient_data'


def test_all_internet_packs_are_considered(profiles):
    profile = profiles['9000000004']
    profile['billing']['resourcePack'].append({'unit_name': 'Гб', 'volume': '1', 'nominal': '3'})
    assert diagnose_internet(profile).reason == 'all_clear'


def test_payment_limits_and_minimum_no_invalid_button(profiles):
    profile = profiles['9000000003']
    profile['payment_limit']['left_rub'] = '50'
    result = diagnose_internet(profile)
    assert result.reason == 'subscription_fee'
    assert all(b['kind'] != 'topup' for b in result.buttons)
    assert 'лимит' in result.text
    # Расчёт даёт 0,01 ₽, но минимальная сумма платежа на стенде — 1 ₽.
    profile['billing']['balance'] = [{'sum': '313'}]
    result = diagnose_internet(profile)
    assert result.facts['topup_rub'] == Decimal('0.01')
    assert all(b['kind'] != 'topup' for b in result.buttons)
    assert 'минимальн' in result.text


def test_no_assumed_amount_if_subscription_data_missing(profiles):
    profile = profiles['9000000003']
    del profile['roaming']['tariff']
    result = diagnose_internet(profile)
    assert result.reason == 'subscription_fee'
    assert all(b['kind'] != 'topup' for b in result.buttons)


def test_regional_restriction_does_not_invent_timing_or_link(profiles):
    profile = profiles['9000000001']
    result = diagnose_internet(profile)
    assert 'Срок снятия ограничений неизвестен' in result.text
    assert result.buttons[0]['url'] == 'https://whitelist.motivtelecom.ru/'
    result = diagnose_internet(profile, whitelist_url='https://official.example/list')
    assert result.buttons[0] == {'kind': 'link', 'label': 'Разрешённые сервисы',
                                  'url': 'https://official.example/list'}
    assert not any(button['kind'] == 'link' for button in
                   diagnose_internet(profile, whitelist_url='http://not-secure.example').buttons)
    assert not any(button['kind'] == 'link' for button in
                   diagnose_internet(profile, whitelist_url='https://[bad-url').buttons)


def test_case_regulation_airplane_mode_speed_and_restricted_services(profiles):
    assert 'авиарежим' in diagnose_internet(profiles['9000000003']).text
    profile = profiles['9000000004']
    profile['available_services'][0]['price_rub'] = '249.50'
    result = diagnose_internet(profile)
    assert 'Скорость снижена' in result.text and '249,50 ₽' in result.text
    assert result.facts['package_price_rub'] == Decimal('249.50')
    assert '230' not in result.text  # цена — из профиля, а не из документа кейса
    assert 'Госуслуги и ВКонтакте' in diagnose_internet(profiles['9000000007']).text


def test_eighth_reason_requires_apn_then_human(profiles):
    result = diagnose_internet(profiles['9000000008'])
    assert 'APN' in result.text
    assert any(b['kind'] == 'reply' and 'оператор' in b['text'] for b in result.buttons)


def test_status_three_without_zero_gigabytes_is_not_subscription_fee(profiles):
    profile = profiles['9000000008']
    profile['roaming']['status_id'] = 3
    assert diagnose_internet(profile).reason == 'all_clear'
    # Не пропускаем более позднюю причину при положительном остатке.
    profile['billing']['balance'] = [{'sum': '-10'}]
    assert diagnose_internet(profile).reason == 'negative_balance'


def test_status_three_requires_known_total_of_all_internet_packages(profiles):
    profile = profiles['9000000003']
    profile['billing']['resourcePack'].append({'unit_name': 'ГБ', 'volume': '1'})
    assert diagnose_internet(profile).reason == 'all_clear'
    profile['billing']['resourcePack'][0]['volume'] = None
    assert diagnose_internet(profile).reason == 'insufficient_data'


def test_exhausted_package_reports_only_known_valid_charge_date(profiles):
    profile = profiles['9000000004']
    result = diagnose_internet(profile)
    assert result.facts['charge_date'] == '17.12.2026'
    assert 'до обновления пакета (плановая дата списания — 17.12.2026)' in result.text
    del profile['billing']['tariff']['tariffPlan']['nextChargeDate']
    profile['roaming']['charge_date'] = 'not-a-date'
    result = diagnose_internet(profile)
    assert 'charge_date' not in result.facts
    assert 'Дата следующего списания неизвестна' in result.text


@pytest.mark.parametrize('allowed', [True, False])
def test_accessible_internet_instructions_match_button(profiles, allowed):
    profile = profiles['9000000007']
    profile['available_services'][3]['can_deactivate'] = allowed
    result = diagnose_internet(profile)
    assert ('по кнопке ниже' in result.text) == allowed
    actions = [b for b in result.buttons if b['kind'] == 'service']
    assert [b['action'] for b in actions] == (['deactivate'] if allowed else [])
