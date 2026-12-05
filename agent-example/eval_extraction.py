"""Измерить точность извлечения суммы, даты и услуги из реплик."""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path

from src.app.config import get_settings
from src.app.features.chat.extraction import extract_fields, parse_fields
from src.app.lib.llm_client import LLMClient, LLMError
from src.app.lib.llm_usage import TokenRates, UsageMeter, print_usage
from src.app.shared.guard import redact_numbers


async def evaluate(path: Path, model: LLMClient, meter: UsageMeter) -> int:
    cases = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if not cases:
        raise ValueError('Набор извлечения пуст')
    fields = ('amount', 'date', 'service')
    matched = Counter()
    complete = 0
    for case in cases:
        message = case['message']
        expected = parse_fields({field: case[field] for field in fields}, redact_numbers(message))
        try:
            actual = await extract_fields(model, message)
        except LLMError as exc:
            status = f'HTTP {exc.status_code}' if exc.status_code else 'нет корректного ответа'
            print(f'{case["id"]}: {status}.')
            if exc.status_code in (401, 403, 404):
                return 2
            continue
        complete += actual == expected
        for field in fields:
            if actual[field] == expected[field]:
                matched[field] += 1
            else:
                print(f'{case["id"]}: ошибка поля {field}')
    for field in fields:
        print(f'{field}: {matched[field]}/{len(cases)}')
    print(f'Все поля: {complete}/{len(cases)}')
    print_usage('Извлечение', meter.take())
    return 0 if complete == len(cases) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path(__file__).with_name('extraction_cases.jsonl'))
    args = parser.parse_args()
    settings = get_settings()
    meter = UsageMeter()
    rates = TokenRates(settings.llm_input_usd_per_million, settings.llm_output_usd_per_million)
    model = LLMClient(settings.llm_base_url, settings.llm_api_key, settings.llm_model,
                      observe_usage=meter.observe(rates, model=settings.llm_model))
    if not model.available:
        parser.exit(2, 'Проверьте LLM_BASE_URL и LLM_MODEL.\n')
    try:
        return asyncio.run(evaluate(args.dataset, model, meter))
    except (OSError, KeyError, ValueError):
        parser.exit(2, 'Не удалось прочитать размеченный набор извлечения.\n')


if __name__ == '__main__':
    raise SystemExit(main())
