"""Fit on earlier blocks, select on 23 Nov - 6 Dec, evaluate once on the final block."""

import argparse
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from random import Random
from statistics import median

from .analytics import ROOT, write_text
from .comparison import FIELDS
from .history_data import load_history
from .history_eval import compare_choices, paired_summary, replay
from .station_history import CONTROLS, VARIANTS, WEIGHTS, add_period, estimate, new_area
from .study import AREAS
from .tune_dispatch import confirmed

BLOCKS = [
    ("ctbk", "2026-10-12", 14),
    ("ctbk-november", "2026-11-09", 14),
    ("ctbk-followup", "2026-11-23", 14),
    ("ctbk-december", "2026-12-07", 10),
]
FROZEN = ROOT / "build" / "station-history.json"
CONTROL = "stock"


def read_block(index):
    file, start, days = BLOCKS[index]
    print(f"Готовлю замеры с {start}…", flush=True)
    metadata, areas = load_history(ROOT / "build" / f"{file}.sqlite", max_bikes=1)
    expected = [(date.fromisoformat(start) + timedelta(days=k)).isoformat() for k in range(days)]
    if metadata["holdout_days"] != expected or metadata["timezone"] != "America/New_York":
        raise ValueError(f"Даты {file} не совпадают с планом эксперимента.")
    if {a["id"]: tuple(a["bbox"]) for a in areas} != {k: bbox for k, _, bbox in AREAS}:
        raise ValueError("Изменились районы исследования.")
    return areas


def evaluate(areas, models, rules, reverse=False):
    results = {}
    for rule in rules:
        rows = []
        for area in areas:
            model = models[area["id"]]
            def score(c, when):
                return estimate(model, c, when, rule)
            rows.extend(replay(area, None if rule == CONTROL else score, reverse=reverse))
        results[rule] = rows
    return results


def totals(rows):
    return {f: sum(row[f] for row in rows) for f in FIELDS}


def choose(results):
    """Fixed objective: most early warnings, then fewer calls without depletion, then simplicity."""
    def objective(mode):
        total = totals(results[mode])
        return total["early"], -total["no_zero"]
    return max(VARIANTS, key=objective)


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def freeze():
    models = {k: {**new_area(), "name": name, "weights": WEIGHTS} for k, name, _ in AREAS}
    for index in (0, 1):
        for area in read_block(index):
            add_period(models[area["id"]], area)
    validation = read_block(2)
    results = evaluate(validation, models, (*CONTROLS, *VARIANTS))
    selected = choose(results)
    for rule, rows in results.items():
        print("Настройка", rule, totals(rows))
    # Refit frequencies using all earlier days, without reading any December test frames.
    for area in validation:
        add_period(models[area["id"]], area)
    payload = {"variant": selected, "models": models, "validation": results, "blocks": BLOCKS[:3]}
    write_text(FROZEN, canonical(payload))
    print("Зафиксирован вариант", selected, "SHA-256", hashlib.sha256(FROZEN.read_bytes()).hexdigest())


def summarise(results):
    stock = results[CONTROL]
    return {
        "totals": {rule: totals(rows) for rule, rows in results.items()},
        "differences": {rule: paired_summary(stock, rows) for rule, rows in results.items() if rule != CONTROL},
    }


def export_csv(validation, test):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=["stage", "rule", "date", "area", "hour", *FIELDS],
                            lineterminator="\n")
    writer.writeheader()
    for stage, results in (("validation", validation), ("test", test)):
        for mode, rows in sorted(results.items()):
            for row in rows:
                writer.writerow(dict(stage=stage, rule=mode, **row))
    write_text(ROOT / "reports" / "station_shifts.csv", stream.getvalue())


def id_sensitivity(areas):
    """Fixed random ID permutations probe the arbitrary tie-break, not sampling error."""
    rng = Random(812)
    samples = []
    for _ in range(200):
        rows = []
        for area in areas:
            order = {sid: rng.random() for sid in sorted(s['id'] for s in area['stations'])}
            rows.extend(replay(area, lambda c, when: order[c["id"]]))
        samples.append(totals(rows))
    stats = {}
    for key in ["issued", "early", "no_zero"]:
        ordered = sorted(row[key] for row in samples)
        stats[key] = [ordered[4], median(ordered), ordered[194]]
    return stats


def diagnostics(area, model, results, selected):
    """Descriptive checks only. Scoring and queueing are complete at this point."""
    events = {(e["id"], e["ts"]): e for e in area["episodes"]}
    opportunities = {(c["id"], c["event_ts"])
                     for frame in area["frames"] for c in frame["candidates"]
                     if c["bikes"] == 1 and confirmed(c, frame["ts"], events)}
    ids = {s["id"] for s in area["stations"]}
    active = {c["id"] for frame in area["frames"] for c in frame["candidates"] if c["bikes"] == 1}
    learned = {sid for sid, s in model["stations"].items() if s["totals"][0]}
    return {
        "testStations": len(ids), "oneBikeStations": len(active),
        "oneBikeWithoutHistory": len(active - learned), "newStationIDs": sorted(ids - model["stations"].keys()),
        "eligibleEpisodes": len(opportunities),
        "results": {rule: totals([r for r in results[rule] if r["area"] == area["id"]])
                    for rule in (CONTROL, selected)},
    }


def area_summary(results, selected, area_id):
    """Exploratory breakdown after selection. Keep the two policies fixed."""
    def rows(rule):
        return [r for r in results[rule] if r["area"] == area_id]

    before, after = rows(CONTROL), rows(selected)
    trend = {}
    for day in sorted({r["date"] for r in before}):
        trend[day] = (sum(r["early"] for r in after if r["date"] == day)
                      - sum(r["early"] for r in before if r["date"] == day))
    rev = {rule: rows(rule + "_reverse") for rule in (CONTROL, selected)}
    return {
        "comparison": paired_summary(before, after),
        "dayDifferences": trend,
        "shifts": {str(h): {rule: sum(r["early"] for r in values if r["hour"] == h)
                            for rule, values in ((CONTROL, before), (selected, after))}
                   for h in sorted({r["hour"] for r in before})},
        "reverse": {
            "results": {rule: totals(values) for rule, values in rev.items()},
            "comparison": paired_summary(rev[CONTROL], rev[selected]),
        },
    }


def daily_chart(areas):
    """Render the paired daily differences in the README without a plotting dependency."""
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="310" viewBox="0 0 900 310">',
        '<title>Разница ранних предупреждений по дням, 7–16 декабря 2026 года</title>',
        '<rect width="900" height="310" fill="#fafbf9"/>',
        '<g font-family="Arial, Helvetica, sans-serif" fill="#1e362c">',
        '<text x="24" y="34" font-size="18">Ранние предупреждения за день · история станции минус правило по ID</text>',
    ]
    peak = max(abs(v) for a in areas.values() for v in a["dayDifferences"].values())
    scale = 91 / max(peak, 1)
    for left, (area_id, title) in zip((24, 474), (("manhattan", "Нижний Манхэттен"), ("queens", "Куинс"))):
        days = areas[area_id]["dayDifferences"]
        parts.append(f'<text x="{left}" y="77" font-size="21" font-weight="bold">{title}</text>')
        parts.append(f'<path d="M{left} 194h400" stroke="#99a9a0"/>')
        for i, (day, value) in enumerate(sorted(days.items())):
            x = left + 20 + i * 40
            height = abs(value) * scale
            color = "#146346" if value > 0 else "#a04023" if value < 0 else "#63736a"
            y = 194 - height if value > 0 else 194
            label = f"{value:+d}".replace("-", "−") if value else "0"
            baseline = y - 7 if value >= 0 else y + height + 18
            parts.extend([
                f'<rect x="{x-13}" y="{y:g}" width="26" height="{height:g}" fill="{color}"/>',
                f'<text x="{x}" y="{baseline:g}" font-size="16" text-anchor="middle" fill="{color}">{label}</text>',
                f'<text x="{x}" y="293" font-size="16" text-anchor="middle">{int(day[-2:])}</text>',
            ])
    parts.append('</g></svg>')
    return "\n".join(parts) + "\n"


def test():
    payload = json.loads(FROZEN.read_text(encoding="utf-8"))
    models, selected = payload["models"], payload["variant"]
    if (canonical(payload["blocks"]) != canonical(BLOCKS[:3]) or selected != choose(payload["validation"])
            or any(m["weights"] != WEIGHTS for m in models.values())):
        raise ValueError("Повторите расчёт с --fit.")
    data = read_block(3)
    results = evaluate(data, models, (*CONTROLS, *VARIANTS))
    reverse = evaluate(data, models, (CONTROL, selected), reverse=True)
    for rule, rows in reverse.items():
        results[rule + "_reverse"] = rows
    summary = summarise(results)
    summary.update({
        "orderSensitivity": id_sensitivity(data),
        "areas": {a["id"]: diagnostics(a, models[a["id"]], results, selected) for a in data},
        "selected": selected, "stationCount": sum(len(a["stations"]) for a in data),
        "first": min(r["date"] for r in results[CONTROL]), "last": max(r["date"] for r in results[CONTROL]),
        "validation": {k: totals(rows) for k, rows in payload["validation"].items()},
        "freezeSHA256": hashlib.sha256(FROZEN.read_bytes()).hexdigest(),
        "reverse": paired_summary(reverse[CONTROL], reverse[selected]),
        "versusNoStation": paired_summary(results["no_station"], results[selected]),
    })
    for area in data:
        key = area["id"]
        facts = summary["areas"][key]
        facts.update(area_summary(results, selected, key))
        facts["choices"] = compare_choices(
            area, lambda c, when: estimate(models[key], c, when, selected)
        )
        print(key, facts["choices"])
    for name, rows in results.items():
        print("Проверка", name, totals(rows))
    print(summary["differences"][selected], "Обратный ID", summary["reverse"])
    export_csv(payload["validation"], results)
    write_text(ROOT / "reports" / "daily_warnings.svg", daily_chart(summary["areas"]))
    write_text(ROOT / "reports" / "station_results.json",
               json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    # Keep one station per line, so the exported model remains reviewable.
    js = canonical({"models": models, "summary": summary}).replace("<", "\\u003c")
    js = js.replace(',"stations":{', ',\n"stations":{').replace(']},"', ']},\n"')
    write_text(ROOT / "dashboard" / "history-data.js", "window.CITI_STATIONS = " + js + ";\n")


def check_export():
    """Reconstruct the comparison without databases or downloaded source files."""
    published = json.loads((ROOT / "reports" / "station_results.json").read_text(encoding="utf-8"))
    stages = {"validation": {}, "test": {}}
    with (ROOT / "reports" / "station_shifts.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            stage, rule = row.pop("stage"), row.pop("rule")
            for key in ("hour", *FIELDS):
                row[key] = int(row[key])
            stages[stage].setdefault(rule, []).append(row)
    validation, final = stages["validation"], stages["test"]
    selected = choose(validation)
    for result, (_, start, days) in ((validation, BLOCKS[2]), (final, BLOCKS[3])):
        expected = {((date.fromisoformat(start) + timedelta(days=d)).isoformat(), area, hour)
                    for d in range(days) for area, _, _ in AREAS for hour in (0, 8, 16)}
        for rule, rows in result.items():
            if {(r["date"], r["area"], r["hour"]) for r in rows} != expected:
                raise ValueError(f"Не совпадают даты, районы или часы в {rule}.")
    # Also validate quotas and mutually exclusive outcomes within every shift.
    tuning = summarise(validation)
    tested = summarise(final)
    reverse = paired_summary(final["stock_reverse"], final[selected + "_reverse"])
    reconstructed = {**tested, "selected": selected, "validation": tuning["totals"], "reverse": reverse,
                     "versusNoStation": paired_summary(final["no_station"], final[selected])}
    if any(published[k] != value for k, value in reconstructed.items()):
        raise ValueError("CSV не совпадает с опубликованными итогами.")
    for key, _, _ in AREAS:
        expected = area_summary(final, selected, key)
        facts = published["areas"][key]
        for rule in (CONTROL, selected):
            if facts["results"][rule] != totals([r for r in final[rule] if r["area"] == key]):
                raise ValueError(f"Итоги по району {key} расходятся со сменами.")
        if any(facts[k] != value for k, value in expected.items()):
            raise ValueError(f"Проверка по району {key} не совпадает с CSV.")
        print(key, expected["comparison"], "Обратный ID", expected["reverse"]["comparison"]["delta_early"])
    if daily_chart(published["areas"]) != (ROOT / "reports" / "daily_warnings.svg").read_text(encoding="utf-8"):
        raise ValueError("График в README не совпадает с результатами по дням.")
    script = (ROOT / "dashboard" / "history-data.js").read_text(encoding="utf-8")
    page = json.loads(script.removeprefix("window.CITI_STATIONS = ").strip().removesuffix(";"))
    payload = {"variant": selected, "models": page["models"], "validation": validation, "blocks": BLOCKS[:3]}
    digest = hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()
    if digest != published["freezeSHA256"] or page["summary"] != published:
        raise ValueError("Штатная модель в дашборде не совпадает с исходным расчётом.")
    print("Сверены параметры и результаты. SHA-256", digest)
    for rule in (CONTROL, selected):
        print(rule, tested["totals"][rule])
    print("Основное сравнение", tested["differences"][selected])
    print("Обратный порядок ID", reverse)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_mutually_exclusive_group()
    steps.add_argument("--fit", action="store_true", help="Только настройка на трёх ранних блоках")
    steps.add_argument("--test", action="store_true", help="Применить ранее зафиксированный вариант")
    steps.add_argument("--from-csv", action="store_true", help="Проверить выгрузку смен без загрузки архивов")
    args = parser.parse_args()
    if args.from_csv:
        check_export()
        return
    if not args.test:
        freeze()
    if not args.fit:
        test()


if __name__ == "__main__":
    main()
