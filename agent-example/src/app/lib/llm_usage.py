"""Учёт фактических токенов и стоимости без текста запросов и ответов."""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class TokenRates:
    """Цена миллиона входных и выходных токенов в долларах."""

    input_usd: float | None = None
    output_usd: float | None = None


def _token_count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


class UsageMeter:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def observe(self, rates: TokenRates, *, model: str) -> Callable[[object], None]:
        def record(usage: object) -> None:
            data = usage if isinstance(usage, dict) else {}
            prompt = _token_count(data.get('prompt_tokens'))
            completion = _token_count(data.get('completion_tokens'))
            price = data.get('cost')
            if type(price) in (float, int) and math.isfinite(price) and price >= 0:
                source = 'provider'
            elif None not in (prompt, completion, rates.input_usd, rates.output_usd):
                price = (prompt * rates.input_usd + completion * rates.output_usd) / 1_000_000
                source = 'estimate'
            else:
                price, source = None, None
            self.calls.append({'model': model, 'prompt_tokens': prompt, 'completion_tokens': completion,
                               'cost_usd': price, 'source': source})
        return record

    def take(self) -> list[dict]:
        calls, self.calls = self.calls, []
        return calls


def valid_usage(records: object) -> bool:
    if not isinstance(records, list):
        return False
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get('model'), str):
            return False
        for key in ('prompt_tokens', 'completion_tokens'):
            if key not in row or (row[key] is not None and _token_count(row[key]) is None):
                return False
        cost = row.get('cost_usd')
        if 'cost_usd' not in row or 'source' not in row:
            return False
        if cost is not None and (type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0):
            return False
        if row.get('source') not in ('provider', 'estimate', None):
            return False
    return True


def print_usage(title: str, records: list[dict]) -> None:
    prompt = [row['prompt_tokens'] for row in records if row['prompt_tokens'] is not None]
    completion = [row['completion_tokens'] for row in records if row['completion_tokens'] is not None]
    known_cost = [row['cost_usd'] for row in records if row['cost_usd'] is not None]
    estimates = sum(row['source'] == 'estimate' for row in records)
    if not records:
        print(f'{title}: данных по токенам и стоимости нет.')
        return
    models = Counter(row['model'] for row in records)
    print(f'{title}: вызовов {len(records)}, вход {sum(prompt)} токенов ({len(prompt)}/{len(records)}), '
          f'выход {sum(completion)} токенов ({len(completion)}/{len(records)}).')
    print('  Вызовы по моделям: ' + ', '.join(f'{model} — {count}' for model, count in models.items()))
    if known_cost:
        print(f'  Стоимость известных вызовов: ${sum(known_cost):.8f} '
              f'({len(known_cost)}/{len(records)}, из них по настроенным ставкам: {estimates}).')
    else:
        print('  Стоимость неизвестна.')
