"""Separate schedule and ranking effects, replaying the published October thresholds."""

import argparse
import csv
import io
import json
from collections import Counter, defaultdict
from datetime import date
from itertools import groupby
from random import Random

from .analytics import NYC, ROOT, write_text
from .dispatch import DEFAULT_BUDGET, SHIFT_HOURS, queue_calls
from .study import AREAS, load_external_study
from .tune_dispatch import (
    NOVEMBER_START, REFERENCE_THRESHOLD, confirmed, default_scenario,
    evaluation_data, expected_days, model_from_risk, rank_policy, validate_dates,
)

PERIODS = (
    (NOVEMBER_START, 'ctbk-november.sqlite'),
    (date(2026, 11, 23), 'ctbk-followup.sqlite'),
)
DAY = 8
RULES = ('stock_all', 'stock_day', 'risk', 'stock_day_reverse', 'risk_reverse')
FIELDS = ('issued', 'early', 'no_zero', 'short_or_uncertain', 'unknown')


def reverse_ties(ranked, threshold, risk):
    """Reverse only the station-ID tie-breaker, preserving all substantive priorities."""
    def key(item):
        score, candidate = item
        return score, candidate["bikes"], -candidate["drop"] if risk else 0

    for decision, candidates in ranked:
        eligible = (item for item in candidates if item[0] <= threshold)
        yield decision, [item for _, group in groupby(eligible, key) for item in reversed(list(group))]


def shift_counts(calls, events):
    result = defaultdict(Counter)
    captured = set()
    for call in calls:
        counts = result[call.decision.shift]
        counts['issued'] += 1
        if call.candidate['hit'] is None:
            counts['unknown'] += 1
        elif not call.candidate['hit']:
            counts['no_zero'] += 1
        elif confirmed(call.candidate, call.decision.timestamp, events):
            # A 30-minute cooldown spans the entire forecast window.
            if call.episode_key() in captured:
                raise ValueError('Повторное предупреждение об одном эпизоде.')
            captured.add(call.episode_key())
            counts['early'] += 1
        else:
            counts['short_or_uncertain'] += 1
    return result


def compare_area(area, frozen, meta, reference):
    frames, episodes = area['frames'], area['episodes']
    horizon = meta['horizon_min']
    decisions, shifts, events, opportunities = evaluation_data(frames, episodes, NYC, horizon)
    expected = {(day, hour) for day in meta['holdout_days'] for hour in range(0, 24, SHIFT_HOURS)}
    if shifts != expected:
        raise ValueError('Не все смены представлены в данных.')
    selected = default_scenario(frozen)
    cutoff = selected['policy']['threshold']
    if selected['policy']['rule'] != 'bucket' or cutoff is None:
        raise ValueError('Ожидался порог модели риска.')
    model = model_from_risk(frozen['risk'])
    passed = {key for key, probability in model[1].items() if 1 - probability <= cutoff}
    if passed != {(1, False, DAY)} or 1 - model[0] <= cutoff:
        raise ValueError('Для новых порогов нужно заново определить часы сравнения.')

    def replay(ranked, threshold):
        return shift_counts(queue_calls(ranked, DEFAULT_BUDGET, threshold), events)

    stock, _ = rank_policy(frames, decisions, 'stock', horizon, model)
    all_hours = replay(stock, REFERENCE_THRESHOLD)
    # Restrict eligibility BEFORE queueing. A previous night call must not block a morning call.
    day = [frame for frame in stock if frame[0].shift_hour == DAY]
    stock_day = replay(day, REFERENCE_THRESHOLD)
    stock_reverse = replay(reverse_ties(day, REFERENCE_THRESHOLD, False), REFERENCE_THRESHOLD)
    del day, stock
    risk, _ = rank_policy(frames, decisions, 'bucket', horizon, model)
    scored = replay(risk, cutoff)
    risk_reverse = replay(reverse_ties(risk, cutoff, True), cutoff)
    if reference:
        for replayed, published in [(all_hours, frozen['baseline']), (scored, selected['test'])]:
            total = sum(replayed.values(), Counter())
            for key, target in [('issued', 'issued'), ('early', 'confirmed_caught'),
                                ('no_zero', 'false'), ('unknown', 'unknown')]:
                if total[key] != published[target] or opportunities != published['confirmed_total']:
                    raise ValueError('Повторный прогон расходится с ноябрьской проверкой.')
    rows = []
    for shift in sorted(shifts):
        for name, result in zip(RULES, (all_hours, stock_day, scored, stock_reverse, risk_reverse), strict=True):
            counts = result[shift]
            rows.append(dict(date=shift[0], area=area['id'], hour=shift[1], rule=name,
                             **{key: counts[key] for key in FIELDS}))
    return rows


def replay_period(start, filename, tuning):
    meta, areas = load_external_study(ROOT / 'build' / filename)
    validate_dates(meta, start)
    for key in ('timezone', 'horizon_min', 'sampling_minutes'):
        if meta[key] != tuning['metadata'][key]:
            raise ValueError(f'Параметр {key} не совпадает с ноябрьским прогоном.')
    frozen = {a['id']: a for a in tuning['areas']}
    if set(frozen) != {a['id'] for a in areas}:
        raise ValueError('Набор районов изменился.')
    rows = []
    for area in areas:
        rows.extend(compare_area(area, frozen[area['id']], meta, start == NOVEMBER_START))
    return rows


def totals(rows, rule):
    return {key: sum(row[key] for row in rows if row['rule'] == rule) for key in FIELDS}


def paired_days(rows, metric):
    """Pair both rules and both areas by local calendar day, including zero days."""
    delta = defaultdict(int)
    for row in rows:
        if row['rule'] in ('risk', 'stock_day'):
            delta[row['date']] += (1 if row['rule'] == 'risk' else -1) * row[metric]
    return [delta[day] for day in sorted(delta)]


def interval(differences):
    random = Random(20261216)
    samples = sorted(sum(random.choices(differences, k=len(differences))) for _ in range(10000))
    return samples[249], samples[9749]


def check_rows(rows, days):
    expected = {(day, area, hour, rule) for day in days for area, _, _ in AREAS
                for hour in range(0, 24, SHIFT_HOURS) for rule in RULES}
    volumes = {}
    for row in rows:
        key = (row['date'], row['area'], row['hour'], row['rule'])
        if key not in expected:
            raise ValueError(f'Лишняя или повторная строка {key}')
        expected.remove(key)
        if (min(row[f] for f in FIELDS) < 0 or row['issued'] > DEFAULT_BUDGET
                or row['issued'] != sum(row[f] for f in FIELDS[1:])):
            raise ValueError(f'Не сходятся исходы {key}')
        if row['rule'] != 'stock_all':
            if row['hour'] != DAY and row['issued']:
                raise ValueError(f'Заявка вне дневной смены {key}')
            if volumes.setdefault(key[:3], row['issued']) != row['issued']:
                raise ValueError(f'Объём заявок различается в смене {key}')
    if expected:
        raise ValueError('Пропущены строки, включая возможные смены без заявок.')


CSV_PATH = ROOT / 'reports' / 'archive' / 'shift_comparison.csv'


def load_csv():
    with CSV_PATH.open(encoding='utf-8', newline='') as source:
        return [{**row, **{k: int(row[k]) for k in ('hour', *FIELDS)}} for row in csv.DictReader(source)]


def export(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    write_text(CSV_PATH, stream.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-csv', action='store_true', help='Пересчитать итоги по готовым сменам без SQLite.')
    args = parser.parse_args()
    if args.from_csv:
        combined = load_csv()
    else:
        tuning = json.loads((ROOT / 'build' / 'tuning-metrics.json').read_text(encoding='utf-8'))
        combined = [row for start, filename in PERIODS for row in replay_period(start, filename, tuning)]
    check_rows(combined, [day for start, _ in PERIODS for day in expected_days(start)])
    if not args.from_csv:
        export(combined)
    for start, _ in PERIODS:
        days = expected_days(start)
        rows = [row for row in combined if row['date'] in days]
        print(days[0], '—', days[-1])
        for rule in RULES:
            print(rule, totals(rows, rule))
        for metric in ('early', 'no_zero'):
            differences = paired_days(rows, metric)
            print(metric, 'Δ', sum(differences), '95%', interval(differences))


if __name__ == '__main__':
    main()
