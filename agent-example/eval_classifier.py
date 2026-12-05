"""Evaluate intent classification and offline routing on labeled messages."""

import argparse
import asyncio
import hashlib
import json
import math
import os
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

import guard
import llm
import main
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


_INTENT_IDS = {intent: index for index, intent in enumerate((None, *INTENTS))}
_TOPICS = {"motiv": "on_topic", "unclear": "unclear", "off_topic": "off_topic"}
_DECISIONS = ("self", "clarify", "handoff")


@dataclass
class Example:
    id: str
    message: str
    topic: str
    intent: str | None
    history: list[dict] = field(default_factory=list)
    decision: str | None = None


def builtin_examples() -> list[Example]:
    rows = [
        (text, "on_topic", intent)
        for intent, texts in _INTENT_TEXTS.items()
        for text in texts.split("|")
    ]
    rows.extend((text, topic, None) for text, topic in _NULL_INTENT)
    examples = [Example(str(index), *row) for index, row in enumerate(rows, start=1)]
    examples.append(Example(
        str(len(examples) + 1), "А в Турции?", "on_topic", "roaming",
        history=[{"role": "user", "content": "Как у Мотива работает роуминг?"}],
    ))
    return examples


def load_examples(path: Path) -> list[Example]:
    examples = []
    ids = set()
    with path.open(encoding="utf-8-sig") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("ожидался JSON-объект")
                row_id, message = row["id"], row["message"]
                if not isinstance(row_id, str) or not row_id.strip() or row_id in ids:
                    raise ValueError("id должен быть непустой уникальной строкой")
                if not isinstance(message, str):
                    raise ValueError("message должен быть строкой")
                topic = _TOPICS[row["scope"]]
                intent_id = row["intent_id"]
                if type(intent_id) is not int or not 0 <= intent_id < len(_INTENT_IDS):
                    raise ValueError("intent_id должен быть целым числом от 0 до 15")
                if topic != "on_topic" and intent_id != 0:
                    raise ValueError("для unclear и off_topic нужен intent_id=0")
                history = row.get("history", [])
                if not isinstance(history, list) or not all(
                    isinstance(item, dict)
                    and item.get("role") in ("user", "assistant")
                    and isinstance(item.get("content"), str)
                    for item in history
                ):
                    raise ValueError("history должен содержать реплики user или assistant с полем content")
                decision = row["decision"]
                if decision not in _DECISIONS:
                    raise ValueError("decision должен быть self, clarify или handoff")
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{path}, строка {line_number}: {exc}") from exc
            ids.add(row_id)
            examples.append(Example(row_id, message, topic, (None, *INTENTS)[intent_id], history, decision))
    if not examples:
        raise ValueError(f"{path}: набор пуст")
    return examples


async def replay_route(message: str, history: list[dict], prediction: dict) -> str:
    """Run the chat routing with saved predictions and an offline profile."""
    async def offline_stand(method, path, token, *, params=None):
        if (method, path, params) == ("GET", "/profile", None):
            return {"owner": {}}
        raise ValueError(f"Для офлайн-оценки нужен тестовый ответ стенда на {method} {path}")

    with (
        patch.object(llm, "classify", return_value=prediction),
        patch.object(llm, "phrase", return_value="Тестовый ответ."),
        patch.object(main, "stand", side_effect=offline_stand),
    ):
        events = [event async for event in main.handle(main.ChatIn(message=message, history=history), "Bearer eval")]
    if not events:
        return "error"
    event = events[-1]
    if event == main.clarify():
        return "clarify"
    return {"handoff": "handoff", "message": "self", "card": "self"}.get(event["type"], "error")


def report(examples: list[Example], predictions: list[dict]) -> float:
    expected = [row.intent for row in examples]
    predicted = [row["classification"]["intent"] for row in predictions]
    matrix = Counter(zip(expected, predicted))
    support = Counter(expected)
    guessed = Counter(predicted)
    scores = []
    for intent in INTENTS:
        denominator = support[intent] + guessed[intent]
        score = 2 * matrix[intent, intent] / denominator if denominator else 0.0
        scores.append(score)
        print(f"{_INTENT_IDS[intent]:2d} {intent}: F1={score:.3f}, примеров={support[intent]}")

    print("\nМатрица ошибок intent_id (строка — эталон, столбец — прогноз):")
    print("   " + "".join(f"{index:4d}" for index in _INTENT_IDS.values()))
    for actual, index in _INTENT_IDS.items():
        print(f"{index:3d}" + "".join(f"{matrix[actual, guess]:4d}" for guess in _INTENT_IDS))
    for row, guess in zip(examples, predicted):
        if row.intent != guess:
            print(f"  {row.id}: intent_id {_INTENT_IDS[row.intent]} → {_INTENT_IDS[guess]}")

    macro = sum(scores) / len(scores)
    topic_ok = sum(row["classification"]["topic"] == example.topic for example, row in zip(examples, predictions))
    print(f"Intent Macro-F1: {macro:.3f}. Topic accuracy: {topic_ok / len(examples):.3f}.")
    timings = sorted(row["elapsed_ms"] for row in predictions)
    print(f"Классификатор: p50={median(timings):.0f} мс, p95={timings[math.ceil(0.95 * len(timings)) - 1]:.0f} мс.")
    return macro


async def evaluate(checkpoint: Path | None, examples: list[Example] | None = None, *, delay: float = 0) -> int:
    if examples is None:
        examples = builtin_examples()

    signature = hashlib.sha256(json.dumps([
        2, os.getenv("LLM_BASE_URL"), os.getenv("LLM_MODEL"), _CLASSIFY_PROMPT,
        [asdict(row) for row in examples],
    ]).encode()).hexdigest()
    predictions = {}
    if checkpoint and checkpoint.exists():
        saved_text = checkpoint.read_text(encoding="utf-8")
        for line in saved_text.splitlines():
            try:
                saved = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(saved, dict) and saved.get("signature") == signature:
                predictions[saved["index"]] = saved["prediction"]
        if saved_text and not saved_text.endswith("\n"):
            with checkpoint.open("a", encoding="utf-8") as file:
                file.write("\n")

    print(f"Готово {len(predictions)} из {len(examples)} ответов.", flush=True)
    made_request = False
    routes = Counter()
    for index, row in enumerate(examples):
        message = guard.redact_numbers(row.message.strip())
        history = [{"role": item["role"], "content": guard.redact_numbers(item["content"])} for item in row.history]
        if index not in predictions:
            if delay and made_request:
                await asyncio.sleep(delay)
            started = perf_counter()
            try:
                prediction = await classify(message, history)
            except LLMError as exc:
                print(f"Замер прерван после {len(predictions)} ответов ({row.id}): {exc}")
                return 2
            made_request = True
            record = {"classification": prediction, "elapsed_ms": (perf_counter() - started) * 1000}
            predictions[index] = record
            if checkpoint:
                with checkpoint.open("a", encoding="utf-8") as file:
                    file.write(json.dumps({"signature": signature, "index": index, "prediction": record}) + "\n")
        if row.decision is not None:
            decision = await replay_route(message, history, predictions[index]["classification"])
            routes[row.decision, decision] += 1
            if row.decision != decision:
                print(f"  {row.id}: маршрут {row.decision} → {decision}")

    macro = report(examples, [predictions[index] for index in range(len(examples))])
    routes_ok = True
    if routes:
        matched = sum(routes[decision, decision] for decision in _DECISIONS)
        total = sum(routes.values())
        routes_ok = matched / total >= 0.90
        print(f"Routing accuracy (офлайн): {matched / total:.3f} ({matched}/{total}).")
        for (expected, predicted), count in sorted(routes.items()):
            print(f"  {expected} → {predicted}: {count}")
    return 0 if macro >= 0.85 and routes_ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, help="Сохранить ответы и продолжить при следующем запуске.")
    parser.add_argument("--dataset", type=Path, help="JSONL с id, message, scope, intent_id, decision и необязательной history.")
    parser.add_argument("--delay", type=float, default=0, help="Пауза в секундах между запросами к модели.")
    args = parser.parse_args()
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("--delay должен быть конечным неотрицательным числом")
    try:
        examples = load_examples(args.dataset) if args.dataset else None
        raise SystemExit(asyncio.run(evaluate(args.checkpoint, examples, delay=args.delay)))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Ошибка оценки: {exc}\n")
