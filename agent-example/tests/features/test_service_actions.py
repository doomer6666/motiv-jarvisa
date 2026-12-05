from src.app.features.account.service_actions import service_action_event


def test_activate_named_service_uses_price_conditions_and_button_from_profile(profiles):
    profile = profiles['9000000004']
    profile['available_services'][0].update(price_rub='230', period='разово', conditions='Действует до обновления пакета.')
    event = service_action_event(profile, 'Подключите ещё 3 ГБ', 'activate')
    assert event['type'] == 'message'
    assert '230,00 ₽' in event['text'] and 'Действует до обновления пакета.' in event['text']
    assert 'кодом из SMS' in event['text']
    button = event['buttons'][0]
    assert (button['kind'], button['service_id'], button['action']) == ('service', 1740, 'activate')


def test_deactivation_button_comes_only_from_allowed_service(profiles):
    profile = profiles['9000000007']
    profile['available_services'][3].update(price_rub=0, period='ежемесячно', conditions='Работает на номере.')
    event = service_action_event(profile, 'Отключить «Доступный интернет»', 'deactivate')
    assert event['buttons'][0]['service_id'] == 2027
    assert event['buttons'][0]['action'] == 'deactivate'
    profile['available_services'][3]['can_deactivate'] = False
    event = service_action_event(profile, 'Отключить «Доступный интернет»', 'deactivate')
    assert all(button['kind'] != 'service' for button in event['buttons'])
    assert 'недоступно' in event['text']


def test_missing_price_or_conditions_never_offers_service_button(profiles):
    profile = profiles['9000000004']
    for missing in ('price_rub', 'conditions'):
        profile['available_services'][0].update(price_rub='230', conditions='Условия')
        del profile['available_services'][0][missing]
        event = service_action_event(profile, 'Подключить 3 ГБ', 'activate')
        assert 'услов' in event['text']
        assert all(button['kind'] != 'service' for button in event['buttons'])


def test_vague_unknown_and_ambiguous_service_never_guessed(profiles):
    profile = profiles['9000000004']
    for request in ('Подключите услугу', 'Подключите 1740'):
        event = service_action_event(profile, request, 'activate')
        assert all(button['kind'] != 'service' for button in event['buttons'])
        assert any(button['kind'] == 'reply' for button in event['buttons'])
    profile['available_services'].append({
        'id': 9999, 'name': 'Пакет 3 ГБ плюс', 'can_activate': True,
        'price_rub': 300, 'conditions': 'Условия',
    })
    event = service_action_event(profile, 'Подключите Пакет 3 ГБ плюс', 'activate')
    assert all(button['kind'] != 'service' for button in event['buttons'])
    assert 'Уточните' in event['text']


def test_single_short_token_does_not_identify_subscription(profiles):
    profile = profiles['9000000011']
    event = service_action_event(profile, 'Отключите, а потом проверьте баланс', 'deactivate')
    assert all(button['kind'] != 'service' for button in event['buttons'])
