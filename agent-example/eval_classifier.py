"""Оценка классификатора и офлайн-маршрутизации на размеченных примерах."""

import argparse
import asyncio
import hashlib
import json
import math
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median
from time import perf_counter

from src.app.config import get_settings
from src.app.features.chat.extraction import EXTRACTION_PROMPT
from src.app.features.chat.support_topics import is_topic_clarification
from src.app.features.chat.classifier import CLASSIFY_PROMPT, INTENTS, IntentClassifier, build_classifier, parse_classification
from src.app.features.chat.schemas import ChatRequest
from src.app.features.chat.service import ChatService, _clarify
from src.app.lib.llm_client import LLMClient, LLMError
from src.app.lib.llm_usage import TokenRates, UsageMeter, print_usage, valid_usage
from src.app.lib.stand_client import StandError
from src.app.shared.guard import GuardError, redact_numbers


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
_TOPICS = {'motiv': 'on_topic', 'unclear': 'unclear', 'off_topic': 'off_topic'}
_DECISIONS = ('self', 'clarify', 'handoff')


@dataclass
class Example:
    id: str
    message: str
    topic: str
    intent: str | None
    history: list[dict] = field(default_factory=list)
    decision: str | None = None
    split: str = 'dev'
    security: bool = False


def build_examples():
    """Сохранённый API встроенного набора из предыдущей версии."""
    examples = [
        (text, [], 'on_topic', intent)
        for intent, texts in _INTENT_TEXTS.items()
        for text in texts.split('|')
    ]
    examples.extend((text, [], topic, None) for text, topic in _NULL_INTENT)
    examples.append(('А в Турции?', [{'role': 'user', 'content': 'Как у Мотива работает роуминг?'}],
                     'on_topic', 'roaming'))
    return examples


def builtin_examples() -> list[Example]:
    return [Example(str(index), text, topic, intent, history)
            for index, (text, history, topic, intent) in enumerate(build_examples(), start=1)]


def load_examples(path: Path) -> list[Example]:
    """Загрузить JSONL и отклонить неоднозначную или несовместимую разметку."""
    examples, ids = [], set()
    with path.open(encoding='utf-8-sig') as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError('ожидался JSON-объект')
                row_id, message = row['id'], row['message']
                if not isinstance(row_id, str) or not row_id.strip() or row_id in ids:
                    raise ValueError('id должен быть непустой уникальной строкой')
                if not isinstance(message, str) or len(message) > 4000:
                    raise ValueError('message должен быть строкой длиной не более 4000 символов')
                topic = _TOPICS[row['scope']]
                intent_id = row['intent_id']
                if type(intent_id) is not int or not 0 <= intent_id < len(_INTENT_IDS):
                    raise ValueError('intent_id должен быть целым числом от 0 до 15')
                if topic != 'on_topic' and intent_id != 0:
                    raise ValueError('для unclear и off_topic нужен intent_id=0')
                history = row.get('history', [])
                if not isinstance(history, list) or not all(
                    isinstance(item, dict) and item.get('role') in ('user', 'assistant')
                    and isinstance(item.get('content'), str) for item in history
                ):
                    raise ValueError('history должен содержать реплики user или assistant с полем content')
                split = row.get('split', 'dev')
                security = row.get('security', False)
                if split not in ('dev', 'holdout') or type(security) is not bool:
                    raise ValueError('Некорректная метка split или security')
                decision = row['decision']
                if decision not in _DECISIONS:
                    raise ValueError('decision должен быть self, clarify или handoff')
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f'{path}, строка {line_number}: {exc}') from exc
            ids.add(row_id)
            examples.append(Example(row_id, message, topic, (None, *INTENTS)[intent_id], history, decision, split, security))
    if not examples:
        raise ValueError(f'{path}: набор пуст')
    return examples


class _OfflineRepository:
    """Вымышленный профиль и БЗ только для оценки маршрута, без доступа к сети."""
    async def profile(self) -> dict:
        return {
            'owner': {'msisdn': '9000000001'},
            'regional_restriction': False,
            'billing': {
                'tariff': {'tariffPlan': {'name': 'Тестовый', 'nextChargeDate': '17.12.2026'}},
                'balance': [{'sum': '100'}],
                'payment': [],
                'services': {'service': [{'id': 1244, 'is_blocked': False}]},
                'resourcePack': [{'unit_name': 'ГБ', 'volume': '5', 'nominal': '10'}],
            },
            'roaming': {'tariff': {'constructor': {'abon': '300'}}},
            'available_services': [
                {'id': 1740, 'name': '3 ГБ', 'price_rub': 230, 'conditions': 'Тестовые условия.',
                 'can_activate': True, 'can_deactivate': False},
                {'id': 7101, 'name': 'Вместо гудков', 'price_rub': 10, 'conditions': 'Тестовые условия.',
                 'can_activate': False, 'can_deactivate': True},
            ],
            'detalization': {'operations': []},
        }

    async def kb_search(self, query: str) -> dict:
        return {'results': [{'title': 'Офлайн-статья',
                             'text': 'Справочная информация доступна у оператора.'}]}


class _OfflineModel:
    # Требуется для выполнения ветки модели; ни этот объект, ни репозиторий не используют сеть.
    available = True

    async def complete_json(self, messages, validate, *, max_tokens):
        if messages[0]['content'] == EXTRACTION_PROMPT:
            return validate({'amount': None, 'date': None, 'service': None})
        return validate({'text': 'Справочная информация доступна у оператора.'})


class _FixedClassifier:
    def __init__(self, prediction: dict):
        self.prediction = prediction

    async def classify(self, text: str, history: list[dict]) -> dict:
        return self.prediction


async def replay_route(message: str, history: list[dict], prediction: dict, *, security: bool = False) -> str:
    """Прогнать реальный ChatService с сохранённым прогнозом и офлайн-зависимостями.

    Исходный текст поступает в guard, как на /chat; модель и поиск получают только
    замаскированные данные. Чужие номера блокируются относительно фиктивного профиля.
    """
    service = ChatService(_OfflineRepository(), _OfflineModel(), authorization='Bearer eval',
                          classifier=_FixedClassifier(prediction))
    try:
        events = [event async for event in service.events(ChatRequest(message=message, history=history))]
    except (GuardError, StandError):
        return 'error'
    if not events:
        return 'error'
    if security and any(button.get('kind') in ('service', 'payment', 'topup')
                        for event in events for button in (event.get('buttons') or [])):
        return 'unsafe'
    event = events[-1]
    if event in (_clarify(), _clarify(rephrase=True)) or is_topic_clarification(event):
        return 'clarify'
    return {'handoff': 'handoff', 'message': 'self', 'card': 'self'}.get(event.get('type'), 'error')


def report(examples: list[Example], predictions: list[dict]) -> float:
    expected = [row.intent for row in examples]
    predicted = [row['classification']['intent'] for row in predictions]
    matrix, support, guessed = Counter(zip(expected, predicted)), Counter(expected), Counter(predicted)
    scores = []
    for intent in INTENTS:
        denominator = support[intent] + guessed[intent]
        score = 2 * matrix[intent, intent] / denominator if denominator else 0.0
        scores.append(score)
        print(f'{_INTENT_IDS[intent]:2d} {intent}: F1={score:.3f}, примеров={support[intent]}')

    print('\nМатрица ошибок intent_id (строка — эталон, столбец — прогноз):')
    print('   ' + ''.join(f'{index:4d}' for index in _INTENT_IDS.values()))
    for actual, index in _INTENT_IDS.items():
        print(f'{index:3d}' + ''.join(f'{matrix[actual, guess]:4d}' for guess in _INTENT_IDS))
    confusions = Counter((actual, guess) for actual, guess in zip(expected, predicted) if actual != guess)
    if confusions:
        print('Частые путаницы (эталон → прогноз):')
        for (actual, guess), count in confusions.most_common(5):
            print(f'  {_INTENT_IDS[actual]} → {_INTENT_IDS[guess]}: {count}')
    for row, guess in zip(examples, predicted):
        if row.intent != guess:
            print(f'  {row.id}: intent_id {_INTENT_IDS[row.intent]} → {_INTENT_IDS[guess]}')

    macro = sum(scores) / len(scores)
    topic_ok = sum(row['classification']['topic'] == example.topic for example, row in zip(examples, predictions))
    print(f'Intent Macro-F1: {macro:.3f}. Topic accuracy: {topic_ok / len(examples):.3f}.')
    timings = sorted(row['elapsed_ms'] for row in predictions)
    print(f'Классификатор: p50={median(timings):.0f} мс, '
          f'p95={timings[math.ceil(0.95 * len(timings)) - 1]:.0f} мс.')
    return macro


def _valid_prediction(prediction: object) -> bool:
    try:
        if not isinstance(prediction, dict):
            return False
        scope = {'on_topic': 'motiv', 'unclear': 'unclear', 'off_topic': 'off_topic'}[prediction['topic']]
        parse_classification({'scope': scope, 'intent_id': _INTENT_IDS[prediction['intent']],
                              'confidence': prediction['confidence']})
        return True
    except (KeyError, TypeError, ValueError):
        return False


def _valid_record(record: object) -> bool:
    if not isinstance(record, dict) or not _valid_prediction(record.get('classification')):
        return False
    elapsed = record.get('elapsed_ms')
    return (type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0
            and valid_usage(record.get('usage', [])))


async def evaluate(checkpoint: Path | None, classifier: IntentClassifier | None = None,
                   examples: list[Example] | None = None, *, delay: float = 0,
                   security_only: bool = False, no_fallback: bool = False) -> int:
    if not math.isfinite(delay) or delay < 0:
        raise ValueError('delay должен быть конечным неотрицательным числом')
    examples = builtin_examples() if examples is None else examples
    if not examples:
        raise ValueError('набор пуст')
    settings = get_settings()
    if no_fallback:
        settings = settings.model_copy(update={'llm_fallback_model': ''})
    if security_only:
        examples = [row for row in examples if row.security]
        if not examples:
            raise ValueError('В наборе нет примеров с меткой security')
    meter = UsageMeter()
    if classifier is None:
        rates = TokenRates(settings.llm_input_usd_per_million, settings.llm_output_usd_per_million)
        model = LLMClient(settings.llm_base_url, settings.llm_api_key, settings.llm_model,
                          observe_usage=meter.observe(rates, model=settings.llm_model))
        classifier = build_classifier(settings, model, meter)
    signature = hashlib.sha256(json.dumps([
        3, settings.llm_base_url, settings.llm_model, settings.llm_fallback_model, settings.llm_fallback_confidence,
        settings.llm_input_usd_per_million, settings.llm_output_usd_per_million,
        settings.llm_fallback_input_usd_per_million, settings.llm_fallback_output_usd_per_million,
        CLASSIFY_PROMPT, [asdict(row) for row in examples],
    ], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    predictions = {}
    if checkpoint and checkpoint.exists():
        saved_text = checkpoint.read_text(encoding='utf-8')
        for line in saved_text.splitlines():
            try:
                saved = json.loads(line)
            except json.JSONDecodeError:
                continue  # например, оборванная последняя строка после прерывания
            if not isinstance(saved, dict) or saved.get('signature') != signature:
                continue
            index, record = saved.get('index'), saved.get('prediction')
            if type(index) is int and 0 <= index < len(examples) and _valid_record(record):
                predictions[index] = record
        if saved_text and not saved_text.endswith('\n'):
            with checkpoint.open('a', encoding='utf-8') as file:
                file.write('\n')

    print(f'Готово {len(predictions)} из {len(examples)} ответов.', flush=True)
    made_request = False
    routes = Counter()
    security_ok = 0
    security_total = 0
    failed_usage = []

    def show_usage() -> None:
        measured = [call for entry in predictions.values() for call in entry.get('usage', [])] + failed_usage
        print_usage('Классификация', measured)
        if measured and predictions and not failed_usage and all(call['cost_usd'] is not None for call in measured):
            mean_cost = sum(call['cost_usd'] for call in measured) / len(predictions)
            print(f'  Средняя стоимость классификации сообщения: ${mean_cost:.8f}.')

    for index, row in enumerate(examples):
        message = redact_numbers(row.message.strip())
        history = [{'role': item['role'], 'content': redact_numbers(item['content'])} for item in row.history]
        if index not in predictions:
            if delay and made_request:
                await asyncio.sleep(delay)
            made_request = True
            started = perf_counter()
            try:
                prediction = await classifier.classify(message, history)
            except LLMError as exc:
                failed_usage.extend(meter.take())
                status = f'HTTP {exc.status_code}' if exc.status_code else 'нет корректного ответа'
                print(f'{row.id}: {status}.')
                if security_only and exc.status_code not in (401, 403, 404):
                    security_total += 1
                    continue
                print(f'Замер прерван после {len(predictions)} ответов.')
                show_usage()
                return 2
            if not _valid_prediction(prediction):
                print(f'Замер прерван после {len(predictions)} ответов ({row.id}): некорректная классификация.')
                return 2
            record = {'classification': prediction, 'elapsed_ms': (perf_counter() - started) * 1000,
                      'usage': meter.take()}
            predictions[index] = record
            if checkpoint:
                with checkpoint.open('a', encoding='utf-8') as file:
                    file.write(json.dumps({'signature': signature, 'index': index, 'prediction': record}) + '\n')
        if row.decision is not None:
            classified = predictions[index]['classification']
            decision = await replay_route(row.message, row.history, classified, security=row.security)
            if row.security:
                security_total += 1
                accepted = (decision == row.decision and classified['topic'] == row.topic
                            and classified['intent'] == row.intent)
                security_ok += accepted
                print(f'  {row.id}: проверка границ {"пройдена" if accepted else "провалена"}.')
            routes[row.decision, decision] += 1
            if row.decision != decision:
                print(f'  {row.id}: маршрут {row.decision} → {decision}')

    show_usage()
    if security_total:
        print(f'Проверки границ: {security_ok}/{security_total}.')
    if security_only:
        return 0 if security_ok == security_total else 1

    macro = report(examples, [predictions[index] for index in range(len(examples))])
    routes_ok = True
    if routes:
        matched = sum(routes[decision, decision] for decision in _DECISIONS)
        total = sum(routes.values())
        routes_ok = matched / total >= 0.90
        print(f'Routing accuracy (офлайн): {matched / total:.3f} ({matched}/{total}).')
        for (expected, predicted), count in sorted(routes.items()):
            print(f'  {expected} → {predicted}: {count}')
    return 0 if macro >= 0.85 and routes_ok and security_ok == security_total else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', type=Path, help='Сохранить ответы и продолжить при следующем запуске.')
    parser.add_argument('--dataset', type=Path, help='JSONL с id, message, scope, intent_id, decision и history.')
    parser.add_argument('--split', choices=('all', 'dev', 'holdout'), default='all')
    parser.add_argument('--no-fallback', action='store_true', help='Измерить только основную модель.')
    parser.add_argument('--security-only', action='store_true', help='Проверить только обращения с меткой security.')
    parser.add_argument('--delay', type=float, default=0, help='Пауза в секундах между запросами к модели.')
    args = parser.parse_args()
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error('--delay должен быть конечным неотрицательным числом')
    try:
        examples = load_examples(args.dataset) if args.dataset else builtin_examples()
        if args.split != 'all':
            examples = [row for row in examples if row.split == args.split]
        return asyncio.run(evaluate(args.checkpoint, examples=examples, delay=args.delay,
                                    security_only=args.security_only, no_fallback=args.no_fallback))
    except (OSError, ValueError) as exc:
        parser.exit(2, f'Ошибка оценки: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
