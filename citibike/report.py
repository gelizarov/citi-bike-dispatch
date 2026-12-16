"""Validate the experiment metrics and regenerate its Markdown and CSV outputs."""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from random import Random

from .analytics import write_text


ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP_ROUNDS = 4_000


def pct(value):
    return '—' if value is None else f'{100 * value:.1f} %'.replace('.', ',')


def dec(value):
    return '—' if value is None else f'{value:.1f}'.replace('.', ',')


def local_period(days):
    first, last = (date.fromisoformat(value).strftime('%d.%m.%Y') for value in (days[0], days[-1]))
    return f'{first}–{last}' if first != last else first


def fraction(numerator, denominator):
    return f'{numerator}/{denominator} ({pct(numerator / denominator if denominator else None)})'


def experiments(data):
    yield 'archive_2024', 'Проверка на архиве 2024 года', data
    if 'external_validation' in data:
        yield 'external_2026', 'Независимая проверка на архиве 2026 года', data['external_validation']


def validate(data):
    meta = data['meta']
    if max(meta['development_days']) >= min(meta['holdout_days']):
        raise ValueError('Период выбора порогов должен закончиться раньше проверки.')
    rule_ids = [entry['id'] for entry in meta['rules']]
    for tag, _, experiment in experiments(data):
        exp_meta = experiment['meta']
        external = tag == 'external_2026'
        if external and (min(exp_meta['holdout_days']) <= max(meta['holdout_days'])
                         or exp_meta['calibration'] != meta['calibration']):
            raise ValueError('Внешняя проверка должна применять мартовские пороги к более поздним данным.')
        for area in experiment['areas']:
            if [row['date'] for row in area['daily']] != exp_meta['holdout_days']:
                raise ValueError(f'Некорректный диапазон дат: {tag}, {area["id"]}')
            for budget in exp_meta['budgets']:
                budget_key = str(budget)
                comparison = area['metrics'][budget_key]
                if len({comparison[rule]['episodes_total'] for rule in rule_ids}) != 1:
                    raise ValueError('Правила сравниваются на разных множествах эпизодов.')
                for rule, row in comparison.items():
                    if row['issued'] > row['shifts'] * budget or row['verified'] != row['issued'] - row['unknown']:
                        raise ValueError(f'Нарушена сверка квоты: {tag}, {area["id"]}, {budget}, {rule}')
                    if row['issued'] != sum(row[key] for key in ('timely_dispatches', 'late', 'false', 'unknown')):
                        raise ValueError(f'Нарушена сверка исходов: {tag}, {area["id"]}, {budget}, {rule}')
                    if not 0 <= row['confirmed_caught'] <= row['timely_caught'] <= row['episodes_total']:
                        raise ValueError(f'Нарушена сверка эпизодов: {tag}, {area["id"]}, {budget}, {rule}')
                    for key in ('issued', 'timely_caught', 'confirmed_caught', 'false', 'unknown', 'episodes_total'):
                        if row[key] != sum(day['metrics'][budget_key][rule][key] for day in area['daily']):
                            raise ValueError(f'Дневные суммы не сходятся: {tag}, {area["id"]}, {budget}, {rule}, {key}')


def delta_range(days, budget, alternative, baseline):
    rows = [day['metrics'][budget] for day in days]
    total = sum(row[baseline]['episodes_total'] for row in rows)
    if len(rows) < 7 or not total:
        return None
    pairs = [(row[baseline]['episodes_total'], row[alternative]['timely_caught'] - row[baseline]['timely_caught'])
             for row in rows]
    rng = Random(202410)
    draws = []
    for _ in range(BOOTSTRAP_ROUNDS):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        denominator = sum(episodes for episodes, _ in sample)
        if denominator:
            draws.append(100 * sum(delta for _, delta in sample) / denominator)
    draws.sort()
    return (100 * sum(delta for _, delta in pairs) / total,
            draws[int(.025 * (len(draws) - 1))], draws[int(.975 * (len(draws) - 1))]) if draws else None


def report_text(data):
    meta = data['meta']
    budget = str(meta['default_budget'])
    labels = {item['id']: item['name'] for item in meta['rules']}
    external = data.get('external_validation')
    evaluation = external if external is not None else data
    sites = evaluation['areas']
    primary = [site['metrics'][budget]['stock'] for site in sites]
    timely = sum(row['timely_caught'] for row in primary)
    early = sum(row['confirmed_caught'] for row in primary)
    empty = sum(row['false'] for row in primary)
    lead = meta['min_lead_min']
    lines = [
        '# Citi Bike. Когда отправлять бригаду',
        '',
        f'**Правило по текущему остатку предупредило о {timely} эпизодах.** '
        f'На проверке {local_period(evaluation["meta"]["holdout_days"])} сравнили три правила '
        f'с порогами, выбранными за {local_period(meta["development_days"])}, '
        f'при лимите {budget} выездов за смену. Для правила по остатку в {early} случаях подтверждён '
        f'запас времени хотя бы в {lead} минут. Ещё {empty} заявок прошли без дефицита в ближайшие {meta["horizon_min"]} минут.',
        '',
        'В отдельной [ноябрьской проверке](tuning.md) сравнили правило по остатку с правилом по риску '
        'при цели сократить число заявок без дефицита.',
        '',
        '## Что получилось',
        '',
        f'| Правило | Манхэттен | Куинс | Подтверждено ≥{lead} мин | Заявки без дефицита |',
        '|---|---:|---:|---:|---:|',
    ]
    for rule, label in labels.items():
        rows = [site['metrics'][budget][rule] for site in sites]
        area_counts = [fraction(row['timely_caught'], row['episodes_total']) for row in rows]
        lines.append(
            f'| {label} | {" | ".join(area_counts)} | {sum(row["confirmed_caught"] for row in rows)} | '
            f'{sum(row["false"] for row in rows)} |'
        )
    lines.extend([
        '',
        'Для каждого района показан охват эпизодов при предупреждении за 10–30 минут '
        'до первого наблюдаемого нуля. Последние две колонки суммируют результаты районов.',
        '',
        '## Лимит выездов',
        '',
        f'| Выезды на смену | Охватило эпизодов | Подтверждено ≥{lead} мин | Заявки без дефицита |',
        '|---|---:|---:|---:|',
    ])
    for cap in meta['budgets']:
        rows = [site['metrics'][str(cap)]['stock'] for site in sites]
        counts = [sum(row[key] for row in rows) for key in ('timely_caught', 'confirmed_caught', 'false')]
        lines.append(f'| {cap} | {counts[0]} | {counts[1]} | {counts[2]} |')
    lines.extend([
        '',
        '## Как проверяли',
        '',
        f'- Пороги выбраны по Манхэттену за {local_period(meta["development_days"])}. '
        f'В проверке {local_period(meta["holdout_days"])} отбор по остатку лидировал в Манхэттене, '
        'а динамика дала небольшой прирост охвата в Куинсе.',
    ])
    if external:
        days = external['meta']['holdout_days']
        ranges = [delta_range(site['daily'], budget, 'trend', 'stock') for site in sites]
        lines.append(f'- На {len(days)} октябрьских днях пороги применены как есть. Подтверждён всего один '
                     'эпизод без доступных соседей в радиусе 500 м. Для таких станций пока мало данных.')
        if all(ranges):
            lines.append('- Эффект динамики по охвату на октябрьских днях. Манхэттен '
                         f'{dec(ranges[0][0])} п. п. (интервал {dec(ranges[0][1])} … {dec(ranges[0][2])}), '
                         f'Куинс {dec(ranges[1][0])} п. п. (интервал {dec(ranges[1][1])} … {dec(ranges[1][2])}). '
                         'Интервалы рассчитаны парным бутстрэпом по дням.')
    lines.extend([
        '- История показывает момент сигнала и последующие остатки. В пилоте понадобится журнал бригад, '
        'чтобы оценить время прибытия и сколько дефицитов удалось предотвратить.',
        '',
        '## Для резюме',
        '',
        'На данных Citi Bike собрал SQL-витрину остатков и симулятор очереди пополнения станций. '
        'Сравнил три правила при лимитах на выезды и паузе на повторные заявки.' + (
            f' Проверил их на {len(external["meta"]["holdout_days"])} новых днях в двух районах '
            'и измерил охват, запас времени и число заявок без дефицита.' if external else ''
        ),
        '',
        '[Проверка порогов нагрузки](tuning.md) · [Методика](methodology.md) · [Все сценарии в CSV](scenarios.csv) · '
        '[Результаты по дням](daily.csv) · [Дашборд](../dashboard/index.html)', '',
    ])
    return '\n'.join(lines)


def scenario_rows(data, daily):
    for tag, _, experiment in experiments(data):
        for area in experiment['areas']:
            groups = area['daily'] if daily else [area]
            for group in groups:
                for budget, by_rule in group['metrics'].items():
                    for rule, counts in by_rule.items():
                        entry = {'experiment': tag, 'area': area['id'], 'budget': int(budget), 'rule': rule}
                        if daily:
                            entry['date'] = group['date']
                        yield {**entry, **counts}


def save_csv(path, rows):
    rows = list(rows)
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metrics', type=Path, default=ROOT / 'build' / 'dispatch-metrics.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports')
    args = parser.parse_args()
    data = json.loads(args.metrics.read_text(encoding='utf-8'))
    validate(data)
    args.output.mkdir(parents=True, exist_ok=True)
    write_text(args.output / 'results.md', report_text(data))
    save_csv(args.output / 'daily.csv', scenario_rows(data, daily=True))
    save_csv(args.output / 'scenarios.csv', scenario_rows(data, daily=False))
    print(f'Результаты сверены и сохранены в {args.output}')


if __name__ == '__main__':
    main()
