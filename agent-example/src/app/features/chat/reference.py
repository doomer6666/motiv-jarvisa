"""Запасные ответы для справочных запросов при недоступности БЗ или модели."""
from __future__ import annotations

import re

from src.app.shared.buttons import operator_button
from .support_topics import clarification, normalized

# Официальный раздел для частных клиентов МОТИВа.
_ROAMING_URL = 'https://motivtelecom.ru/sverdlovsk_oblast/roaming-i-mezhdugorodnyaya-svyaz/roaming'
# Публичные инструкции Apple и Android по настройке точки доступа.
_APPLE_URL = 'https://support.apple.com/ru-ru/111785'
_ANDROID_URL = 'https://support.google.com/android/answer/9059108?hl=ru-RU'


def reference_fallback(intent: str | None, message: str, *, country: str | None) -> dict | None:
    text = normalized(message)

    if intent == 'roaming':
        if not country and re.search(r'не работает|нет связи|стоимост|сколько стои|цена', text):
            return clarification('roaming', 'роуминг')
        intro = ('Не удалось подтвердить условия для указанной страны.' if country
                 else 'Условия роуминга зависят от страны и вида связи.')
        return {'type': 'message',
                'text': f'{intro} Откройте раздел МОТИВа и выберите страну или город поездки.',
                'buttons': [{'kind': 'link', 'label': 'Условия роуминга МОТИВа', 'url': _ROAMING_URL}]}

    if intent == 'no_signal':
        if re.search(r'звони|звонк', text):
            instructions = ('Если сеть отображается, проверьте, проходят ли звонки на другие номера '
                            'и принимаются ли входящие. Напишите, что именно показывает телефон.')
        else:
            instructions = ('Включите и выключите авиарежим, затем проверьте, видит ли телефон SIM-карту '
                            'и появилась ли сеть. Если остаётся только SOS или сети нет, сообщите, что '
                            'написано на экране и где возникла проблема.')
        return {'type': 'message', 'text': instructions, 'buttons': [operator_button()]}

    if intent == 'modem_settings':
        if re.search(r'стои|цена|тариф|сутки|платн', text):
            instructions = ('Уточните, хотите настроить раздачу или узнать условия по тарифу. '
                            'Подтверждённых условий по вашему запросу сейчас нет.')
        elif re.search(r'разда|точк\w* доступа|айфон|iphone|андроид|android', text):
            return {'type': 'message',
                    'text': 'Включите мобильные данные и проверьте интернет на самом телефоне. '
                            'На Android включите «Точка доступа» в быстрых настройках. '
                            'На iPhone откройте «Настройки» → «Режим модема» и разрешите подключение. '
                            'На другом устройстве выберите эту сеть Wi-Fi и введите пароль точки доступа.',
                    'buttons': [{'kind': 'link', 'label': 'Инструкция Android', 'url': _ANDROID_URL},
                                {'kind': 'link', 'label': 'Инструкция iPhone', 'url': _APPLE_URL}]}
        else:
            instructions = ('Напишите модель модема и устройство, к которому его подключаете. '
                            'Уточните, видит ли это устройство модем. По этим данным можно подобрать инструкцию.')
        return {'type': 'message', 'text': instructions, 'buttons': [operator_button()]}

    return None
