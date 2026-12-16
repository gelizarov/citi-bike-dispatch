"""Build the dispatch threshold report and dashboard export from the two replays."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from .analytics import ROOT, write_text
from .dispatch import SHIFT_HOURS
from .report import local_period
from .tune_dispatch import PRIOR_WEIGHT, model_from_risk, risk_thresholds


def days(data, field):
    values = data[field]
    if not values or values != sorted(set(values)):
        raise ValueError(f'Некорректный период: {field}.')
    for day in values:
        date.fromisoformat(day)
    return values


def check_metrics(row, dispatch_cap):
    if (row['shifts'] <= 0 or not 0 <= row['false'] <= row['issued'] <= row['shifts'] * dispatch_cap
            or not 0 <= row['confirmed_caught'] <= min(row['confirmed_total'], row['issued'] - row['false'])):
        raise ValueError('Не сходятся заявки, подтверждённые эпизоды или квота выездов.')
    if abs(row['false'] / row['shifts'] - row['false_per_shift']) > 1e-8:
        raise ValueError('Не сходится среднее число заявок за смену.')


def validate(tuning, diagnostics):
    meta = tuning['metadata']
    fit = days(meta, 'fit_days')
    calibration = days(meta, 'threshold_fit_days')
    test = days(meta, 'holdout_days')
    all_calibration = days(meta, 'calibration_days')
    if fit + calibration != all_calibration or fit[-1] >= calibration[0] or calibration[-1] >= test[0]:
        raise ValueError('Периоды оценки вероятностей, выбора порога и проверки должны идти по порядку.')
    if (diagnostics['period']['start'], diagnostics['period']['end']) != (all_calibration[0], all_calibration[-1]):
        raise ValueError('Октябрьский разбор заявок и период настройки не совпадают.')
    if (diagnostics['total'] != sum(diagnostics['classes'].values())
            or diagnostics['total'] != sum(area['total'] for area in diagnostics['areas'])):
        raise ValueError('Число октябрьских заявок не сходится с разбивкой.')
    for area in tuning['areas']:
        baseline = area['baseline']
        check_metrics(baseline, meta['dispatch_cap'])
        if [row['false_limit'] for row in area['scenarios']] != meta['false_limits']:
            raise ValueError(f'Неполный набор рабочих лимитов: {area["name"]}.')
        for scenario in area['scenarios']:
            calibration_metrics, test_metrics = scenario['calibration'], scenario['test']
            limit = scenario['false_limit']
            for metrics in (calibration_metrics, test_metrics):
                check_metrics(metrics, meta['dispatch_cap'])
                if metrics['false_limit_met'] != (metrics['false'] <= limit * metrics['shifts']):
                    raise ValueError('Признак соблюдения цели не сходится с исходными числами.')
            if not calibration_metrics['false_limit_met']:
                raise ValueError('Политика нарушила цель на выборе порога.')
            for key in ('confirmed_total', 'shifts'):
                if test_metrics[key] != baseline[key]:
                    raise ValueError('Политики сравниваются на разных сменах или эпизодах.')


def table_line(area, limit, rule, metrics, status):
    average = f'{metrics["false_per_shift"]:.2f}'.replace('.', ',')
    return (
        f'| {area} | {limit} | {rule} | {metrics["confirmed_caught"]} / {metrics["confirmed_total"]} | '
        f'{metrics["false"]} ({average}) | {metrics["issued"]} | {status} |'
    )


def policy_label(policy, rules):
    threshold = policy['threshold']
    if threshold is None:
        return 'Без заявок'
    rule = policy['rule']
    if rule == 'bucket':
        probability = f'{100 * (1 - threshold):.3f}'.replace('.', ',')
        return f'Риск дефицита с запасом ≥ {probability} %'
    threshold_text = f'{threshold:g}'.replace('.', ',')
    return f'{rules[rule]} ≤ {threshold_text} вел.' if rule == 'stock' else f'Прогноз остатка ≤ {threshold_text} вел.'


def takeaway(tuning):
    target = tuning['metadata']['false_limits'][1]
    choices = []
    selected = []
    for area in tuning['areas']:
        feasible = [row for row in area['scenarios']
                    if row['test']['false_limit_met'] and row['test']['confirmed_caught'] > 0]
        if feasible:
            tighter = [row for row in feasible if row['false_limit'] <= target]
            winner = max(tighter or feasible, key=lambda row: (row['test']['confirmed_caught'], -row['test']['issued']))
            metrics = winner['test']
            baseline = area['baseline']
            selected.append((baseline, metrics))
            average = f'{metrics["false_per_shift"]:.2f}'.replace('.', ',')
            choices.append(f'**{area["name"]}.** При цели {winner["false_limit"]} получилось в среднем '
                           f'{average} заявки без дефицита за смену. Подтверждённый запас времени был у '
                           f'{metrics["confirmed_caught"]} эпизодов при {metrics["issued"]} заявках. '
                           f'У исходного правила — {baseline["confirmed_caught"]} эпизодов при {baseline["issued"]} заявках.')
    if not choices:
        return 'На ноябрьской проверке ни один из проверенных режимов не дал подтверждённых эпизодов при соблюдении цели.'
    if len(selected) == len(tuning['areas']):
        previous_false = sum(baseline['false'] for baseline, _ in selected)
        tuned_false = sum(metrics['false'] for _, metrics in selected)
        previous_confirmed = sum(baseline['confirmed_caught'] for baseline, _ in selected)
        tuned_confirmed = sum(metrics['confirmed_caught'] for _, metrics in selected)
        choices.append(f'В сумме число заявок без дефицита изменилось с **{previous_false} до {tuned_false}**. '
                       f'Число эпизодов с подтверждённым запасом изменилось с **{previous_confirmed} до {tuned_confirmed}**.')
    return '\n\n'.join(choices)


def report_text(tuning, diagnostics):
    meta = tuning['metadata']
    rules = {rule['id']: rule['name'] for rule in meta['rules']}
    lead = meta['min_lead_min']
    horizon = meta['horizon_min']
    classes = diagnostics['classes']
    total = diagnostics['total']
    increases = classes['ends_above_one'] + classes['temporary_increase']
    other = total - classes['flat_one'] - increases
    lines = [
        '# Citi Bike. Порог для выезда',
        '',
        takeaway(tuning),
        '',
        f'**Ноябрь, {local_period(meta["holdout_days"])}.** Смен в каждом районе — {tuning["areas"][0]["baseline"]["shifts"]}. '
        f'Для всех правил действует максимум {meta["dispatch_cap"]} заявок за {meta["shift_hours"]}-часовую смену '
        f'и пауза {meta["cooldown_min"]} минут '
        'между заявками на одну станцию.',
        '',
        f'| Район | Цель без дефицита за смену, средняя | Правило | Эпизоды с запасом ≥{lead} мин | '
        'Заявки без дефицита, всего (за смену) | Все заявки | Цель в ноябре |',
        '|---|---:|---|---:|---:|---:|---|',
    ]
    met = 0
    met_with_calls = count = 0
    for area in tuning['areas']:
        name = area['name']
        lines.append(table_line(name, '—', 'Исходное · остаток ≤ 1', area['baseline'], '—'))
        for row in area['scenarios']:
            label = policy_label(row['policy'], rules)
            met += row['test']['false_limit_met']
            met_with_calls += row['test']['false_limit_met'] and row['test']['issued'] > 0
            count += 1
            lines.append(table_line(name, row['false_limit'], label, row['test'],
                                    'Да' if row['test']['false_limit_met'] else 'Нет'))
    flat = ', '.join(f'{area["name"]} — {area["classes"]["flat_one"]} из {area["total"]}'
                     for area in diagnostics['areas'])
    october = (
        f'**Октябрь.** Разобрали {total} заявок исходного правила без дефицита в следующие {horizon} минут. '
        f'В **{classes["flat_one"]}** случаях на снимках оставался один велосипед ({flat}). '
        f'В **{increases}** случаях остаток рос, из них в {classes["temporary_increase"]} он снова опускался до одного.'
    )
    if other:
        october += f' Ещё {other} случаев потребовали отдельной классификации.'
    lines.extend([
        '',
        f'Цель по среднему числу заявок без дефицита соблюдена в {met} из {count} сценариев, из них {met_with_calls} с заявками. '
        'В охвате учитываются эпизоды, о которых по архиву можно было предупредить с подтверждённым запасом. '
        'Заявки с поздним или непроверяемым исходом входят в общий объём.',
        '',
        october + ' Снимки показывают рост остатка, а его причину по ним определить нельзя.',
        '',
        '### Как настраивали',
        '',
        f'Вероятности оценены за {local_period(meta["fit_days"])} по остатку, его динамике и времени смены. '
        f'Пороги в каждом районе выбраны за {local_period(meta["threshold_fit_days"])} по максимальному числу '
        'подтверждённых эпизодов при заданной средней нагрузке. В ноябре применили те же правила и пороги.',
        '',
        f'Запас в {lead} минут считается подтверждённым, если последний положительный статус перед наблюдаемым '
        f'нулём был как минимум через {lead} минут после заявки. Исторический прогон позволяет сравнить заявки. '
        'Для оценки эффекта реального пополнения нужен журнал бригад.',
        '',
        '[Как строится очередь и определяются эпизоды](methodology.md)',
        '',
    ])
    return '\n'.join(lines)


def dashboard_metrics(metrics):
    return {
        'issued': metrics['issued'],
        'false': metrics['false'],
        'confirmed': metrics['confirmed_caught'],
    }


def dashboard_risk(area):
    risk = area.get('risk')
    if not isinstance(risk, dict) or not isinstance(risk.get('groups'), list) or not risk['groups']:
        raise ValueError('Нет октябрьских групп риска. Повтори расчёт через citibike.tune_dispatch.')
    prior = risk.get('prior')
    if (type(prior) not in (int, float) or not 0 <= prior <= 1
            or type(risk.get('weight')) is not int or risk['weight'] != PRIOR_WEIGHT):
        raise ValueError('Некорректны средний риск района или вес сглаживания.')
    for row in risk['groups']:
        if (not isinstance(row, dict) or type(row.get('falling')) is not bool
                or any(type(row.get(field)) is not int for field in ('bikes', 'hour', 'n', 'k'))
                or not 1 <= row['bikes'] <= 4 or row['hour'] not in range(0, 24, SHIFT_HOURS)
                or row['n'] <= 0 or not 0 <= row['k'] <= row['n']):
            raise ValueError('Некорректная группа риска. Проверь остаток, динамику, смену и число наблюдений.')
    if prior != sum(row['k'] for row in risk['groups']) / sum(row['n'] for row in risk['groups']):
        raise ValueError('Средний риск района не совпадает с долей по всем группам.')
    model = model_from_risk(risk)
    if len(model[1]) != len(risk['groups']):
        raise ValueError('В модели повторяется группа риска.')
    thresholds = risk_thresholds(model)
    for scenario in area['scenarios']:
        policy = scenario['policy']
        threshold = policy.get('threshold')
        if policy['rule'] == 'bucket' and (type(threshold) not in (int, float) or threshold not in thresholds):
            raise ValueError('Порог сценария не совпадает с октябрьской моделью риска.')
    return risk


def dashboard_text(tuning):
    areas = [
        {
            'id': area['id'],
            'name': area['name'],
            'shifts': area['baseline']['shifts'],
            'opportunities': area['baseline']['confirmed_total'],
            'risk': dashboard_risk(area),
            'baseline': dashboard_metrics(area['baseline']),
            'scenarios': [
                {
                    'goal': row['false_limit'],
                    'rule': row['policy']['rule'],
                    'cutoff': 1 - row['policy']['threshold'] if row['policy']['rule'] == 'bucket' else None,
                    'met': row['test']['false_limit_met'],
                    'metrics': dashboard_metrics(row['test']),
                }
                for row in area['scenarios']
            ],
        }
        for area in tuning['areas']
    ]
    payload = json.dumps({'areas': areas}, ensure_ascii=False, indent=2, allow_nan=False).replace('<', '\\u003c')
    return f'window.CITI_BIKE_NOVEMBER = {payload};\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metrics', type=Path, default=ROOT / 'build' / 'tuning-metrics.json')
    parser.add_argument('--diagnostics', type=Path, default=ROOT / 'build' / 'tuning-diagnostics.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports' / 'tuning.md')
    parser.add_argument('--dashboard', type=Path, default=ROOT / 'dashboard' / 'november.js')
    args = parser.parse_args()
    tuning = json.loads(args.metrics.read_text(encoding='utf-8'))
    diagnostics = json.loads(args.diagnostics.read_text(encoding='utf-8'))
    validate(tuning, diagnostics)
    dashboard = dashboard_text(tuning)
    write_text(args.output, report_text(tuning, diagnostics))
    write_text(args.dashboard, dashboard)
    print(f'Отчёт сохранён в {args.output}\nДанные для выбора сценария сохранены в {args.dashboard}')


if __name__ == '__main__':
    main()
