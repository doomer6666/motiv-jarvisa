"""Measure Macro-F1 for the 15 intents and accuracy for the three topic labels."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path

from llm import INTENTS, LLMError, _CLASSIFY_PROMPT, classify


_INTENT_TEXTS = {
    "internet_not_working": (
        "Мобильные данные включены, но ничего не грузит|Инета нет с утра, гляньте плиз|"
        "Сайты не открываются через симку|Связь есть, интернет так и не появился|"
        "На значке сети всё есть, но ни одно приложение не подключается|Пропал мобильный интернет"
    ),
    "get_tariff": (
        "Как называется мой тариф?|Какой план у меня подключен?|Хочу узнать текущий тариф|"
        "Покажите параметры моего тарифа|Здравствуйте, тариф можно узнать?|Что за пакетный тариф у меня стоит?"
    ),
    "no_signal": (
        "Пишет нет сети и звонки не идут|Пропала сотовая связь, входящие не приходят|"
        "Вместо палочек только экстренные вызовы|Телефон сеть не ловит|"
        "Симка не регистрируется в сети|Не могу позвонить, сигнала ноль"
    ),
    "dispute_charge": (
        "Куда делись деньги с баланса за ночь?|За какую услугу сняли 99 рублей?|"
        "Эту подписку не заказывала, не согласна со списанием|За что деньги сняли?|"
        "Оспариваю снятие абонплаты|Погода какая завтра и почему со счёта списали деньги?"
    ),
    "payment_not_received": (
        "Перевела через банк, баланс не изменился|Пополнение где-то зависло|"
        "Чек есть, деньги на номер не пришли|Давно пополнил, платёж всё ещё не вижу|"
        "Положила на свой номер, зачисления нет|Где платёж? Пополнил вчера, денег всё ещё нет"
    ),
    "block_or_unblock_number": (
        "Потерял телефон, заблокируйте мой номер|Как снять блокировку со своей симки?|"
        "Нужно временно приостановить мой номер|Хочу снова разблокировать сим после кражи|"
        "Заблокируйте доступ к номеру, симка потерялась|Верните доступ к заблокированному номеру"
    ),
    "slow_internet": (
        "Интернет есть, но страницы ползут|Видео всё время буферит по мобильной сети|"
        "Еле грузит, но всё-таки работает|Скорость сети стала совсем низкой|"
        "Мобильная загрузка файла идёт по несколько минут|Почти не тянет стрим, мобильные данные работают"
    ),
    "change_tariff": (
        "Хочу перейти на тариф подешевле|Можно поменять мой текущий тариф?|"
        "Подберите другой тариф, на этом переплачиваю|Как перейти на новый тарифный план?|"
        "Переведите номер на другой тариф|Переключите меня на план с большим пакетом минут"
    ),
    "deactivate_service": (
        "Отключите мне подписку|Хочу убрать Доступный интернет|"
        "Как отменить платную опцию?|Дополнительный пакет больше не нужен, снимите его|"
        "Выключите платные гудки|Уберите услугу, которая списывает деньги каждый день"
    ),
    "roaming": (
        "Симка будет работать за границей?|Сколько стоит позвонить из Казахстана с моего номера?|"
        "Есть условия связи для поездки в Турцию?|Как работает роуминг за пределами России?|"
        "Еду в отпуск, что с интернетом в Грузии?|Как пользоваться своим номером за рубежом?"
    ),
    "modem_settings": (
        "Как раздать интернет с телефона на ноутбук?|Нужны параметры APN для роутера|"
        "Как включить режим модема на айфоне?|Что ввести в настройки точки доступа?|"
        "Где настройки мобильного интернета для модема?|Как настроить точку доступа на андроиде?"
    ),
    "subscription_fee_date": (
        "Какого числа спишется абонплата?|Когда следующий платёж за тариф?|"
        "В какой день обновится месяц по тарифу?|Назовите дату следующего списания за тариф|"
        "Оплата тарифа будет сегодня или завтра?|Когда с баланса снимут ежемесячный платёж?"
    ),
    "data_limit": (
        "Сколько гигабайтов осталось?|Я уже израсходовал весь мобильный пакет?|"
        "Сколько минут и мегабайтов у меня ещё есть?|Проверьте остатки по интернету|"
        "Покажите лимит по пакету и сколько уже ушло|Остались ли СМС или лимит закончился?"
    ),
    "activate_service": (
        "Можно подключить ещё 3 ГБ?|Хочу активировать дополнительный пакет минут|"
        "Добавьте пакет интернета, пожалуйста|Как включить услугу Мобильный интернет?|"
        "Мне нужна подписка на гудки, подключите|Подключите пакет СМС к моему тарифу"
    ),
    "get_balance": (
        "Сколько денег сейчас на моём счёте?|Баланс покажите|Я в минусе или нет?|"
        "Остаток денег по номеру какой?|На счёте есть средства?|Хочу узнать текущий баланс телефона"
    ),
}

_NULL_INTENT = [
    ("Привет", "unclear"), ("Специалист", "unclear"),
    ("Алексей", "unclear"), ("Помогите, пожалуйста", "unclear"),
    ("Посоветуй фильм на вечер", "off_topic"), ("Какая завтра погода в Перми?", "off_topic"),
    ("Научи варить борщ", "off_topic"), ("Кто выиграл вчерашний матч?", "off_topic"),
    ("Верните ошибочный платёж", "on_topic"), ("Хочу перенести номер к вам", "on_topic"),
]


async def evaluate(checkpoint: Path | None) -> int:
    examples = [
        (text, [], "on_topic", intent)
        for intent, texts in _INTENT_TEXTS.items()
        for text in texts.split("|")
    ]
    examples.extend((text, [], topic, None) for text, topic in _NULL_INTENT)
    examples.append(("А в Турции?", [{"role": "user", "content": "Как у Мотива работает роуминг?"}], "on_topic", "roaming"))

    signature = hashlib.sha256(json.dumps([
        os.getenv("LLM_BASE_URL"), os.getenv("LLM_MODEL"), _CLASSIFY_PROMPT, examples,
    ]).encode()).hexdigest()
    predictions = {}
    if checkpoint and checkpoint.exists():
        for line in checkpoint.read_text(encoding="utf-8").splitlines():
            saved = json.loads(line)
            if saved["signature"] == signature:
                predictions[saved["index"]] = saved["prediction"]

    print(f"Готово {len(predictions)} из {len(examples)} ответов.", flush=True)
    for index, (text, history, _, _) in enumerate(examples):
        if index in predictions:
            continue
        try:
            prediction = await classify(text, history)
        except LLMError as exc:
            print(f"Замер прерван после {len(predictions)} ответов: {exc}")
            return 2
        predictions[index] = prediction
        if checkpoint:
            with checkpoint.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"signature": signature, "index": index, "prediction": prediction}) + "\n")

    expected = [row[3] for row in examples]
    predicted = [predictions[index]["intent"] for index in range(len(examples))]
    scores = []
    for intent in INTENTS:
        tp = sum(actual == intent and guess == intent for actual, guess in zip(expected, predicted))
        score = 2 * tp / (expected.count(intent) + predicted.count(intent))
        scores.append(score)
        print(f"{intent}: F1={score:.3f}")
    macro = sum(scores) / len(scores)
    topic_ok = sum(predictions[index]["topic"] == row[2] for index, row in enumerate(examples))
    print(f"Intent Macro-F1: {macro:.3f}. Topic accuracy: {topic_ok / len(examples):.3f}.")
    return 0 if macro >= 0.85 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, help="Сохранить ответы и продолжить при следующем запуске.")
    raise SystemExit(asyncio.run(evaluate(parser.parse_args().checkpoint)))
