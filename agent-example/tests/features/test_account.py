from src.app.features.account.cards import tariff_card
from src.app.features.account.service import charges_event


def test_tariff_card_uses_billing_and_roaming(profiles):
    event = tariff_card(profiles['9000000008'])
    assert event['type'] == 'card'
    rows = {row['label']: row['value'] for row in event['rows']}
    assert rows == {
        'Тариф': 'Тестовый', 'Баланс': '120,00 ₽', 'Абонентская плата': '313,00 ₽',
        'Следующее списание': '17.12.2026', 'Интернет': '4,5 из 10 ГБ',
        'Минуты': '120 из 300 мин', 'SMS': '7 из 50 SMS',
    }


def test_card_zero_missing_values_and_iso_date(profiles):
    profile = profiles['9000000004']
    del profile['billing']['tariff']['tariffPlan']['nextChargeDate']
    profile['roaming']['charge_date'] = '2027-01-02T00:00:00Z'
    del profile['billing']['balance']
    event = tariff_card(profile)
    rows = {row['label']: row['value'] for row in event['rows']}
    assert rows['Интернет'] == '0 из 10 ГБ'
    assert rows['Баланс'] == 'Нет данных'
    assert rows['Следующее списание'] == '02.01.2027'


def test_card_multiple_internet_packs_do_not_disappear(profiles):
    profile = profiles['9000000004']
    profile['billing']['resourcePack'].append({'unit_name': 'Гб', 'volume': '2', 'nominal': '3'})
    values = [row['value'] for row in tariff_card(profile)['rows'] if row['label'] == 'Интернет']
    assert values == ['0 из 10 ГБ', '2 из 3 ГБ']


def test_subscriber_11_paid_subscriptions(profiles):
    event = charges_event(profiles['9000000011'])
    assert event['type'] == 'card'
    assert {row['label']: row['value'] for row in event['rows']} == {
        'Подписка А': '25,00 ₽', 'Подписка Б': '8,00 ₽',
    }
    buttons = [button for button in event['buttons'] if button['kind'] == 'service']
    assert len(buttons) == 1
    assert buttons[0]['service_id'] == 7101
    assert buttons[0]['action'] == 'deactivate'
    assert all('313' not in row['value'] and '3,00' not in row['value'] for row in event['rows'])


def test_detalization_missing_is_not_zero_cost(profiles):
    profile = profiles['9000000011']
    del profile['detalization']
    result = charges_event(profile)
    assert result['type'] == 'message'
    assert 'недоступна' in result['text']


def test_malformed_detalization_not_reported_as_complete(profiles):
    profile = profiles['9000000011']
    profile['detalization']['operations'].append({'type': 'fee', 'service_id': 7103, 'price': None})
    event = charges_event(profile)
    assert event['type'] == 'message'
    assert 'полностью' in event['text']
