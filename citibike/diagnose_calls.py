"""Describe the observed inventory paths after the October stock rule's false calls."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from .analytics import CLOCK_SKEW_SECONDS, ROOT, STALE_SECONDS, write_text
from .dispatch import DEFAULT_BUDGET, MIN_LEAD_MIN, SHIFT_HOURS, decision_at, queue_calls, rank_frames
from .study import load_external_study, open_database


PERIOD = {"start": "2026-10-12", "end": "2026-10-25"}
REFERENCE = {
    "manhattan": {"issued": 415, "false": 266},
    "queens": {"issued": 420, "false": 339},
}
DEFINITIONS = {
    "flat_one": {
        "label": "Остаток держался на одном велосипеде",
        "description": "Во всех снимках после заявки и до конца окна показывался один велосипед.",
    },
    "ends_above_one": {
        "label": "К концу окна стало больше одного велосипеда",
        "description": "Последний снимок в 30-минутном окне показывал два велосипеда или больше.",
    },
    "temporary_increase": {
        "label": "Остаток вырос и снова снизился до одного",
        "description": "Хотя бы один снимок показывал два велосипеда или больше, последний — один.",
    },
    "zero_without_episode": {
        "label": "Был нулевой снимок без начала эпизода",
        "description": "В окне нашёлся нулевой снимок, хотя определение нового эпизода не сработало.",
    },
    "no_followup": {
        "label": "Нет пригодных снимков после заявки",
        "description": "В 30-минутном окне не найдено ни одного актуального статуса работающей станции.",
    },
}


def history(db, call, horizon_seconds):
    start = call.decision.timestamp
    return db.execute(
        """
        SELECT observed_at, bikes
        FROM snapshots
        WHERE observed_at > ? AND observed_at <= ? AND station_id = ?
          AND is_installed = 1 AND is_renting = 1 AND bikes >= 0
          AND reported_at BETWEEN observed_at - ? AND observed_at + ?
        ORDER BY observed_at
        """,
        (start, start + horizon_seconds, call.candidate["id"], STALE_SECONDS, CLOCK_SKEW_SECONDS),
    ).fetchall()


def classify(bikes):
    """Audit exceptions first, then classify by the final and maximum stock."""
    if not bikes:
        return "no_followup"
    if 0 in bikes:
        return "zero_without_episode"
    if bikes[-1] > 1:
        return "ends_above_one"
    if max(bikes) > 1:
        return "temporary_increase"
    return "flat_one"


def example_record(call, rows, category, area, station_names, timezone):
    start = call.decision.timestamp
    station_id = call.candidate["id"]
    return {
        "area_id": area,
        "class_id": category,
        "station_id": station_id,
        "station_name": station_names[station_id],
        "call_time_local": datetime.fromtimestamp(start, timezone).isoformat(),
        "bikes_at_call": call.candidate["bikes"],
        "observations": [
            {"minutes_after_call": round((row["observed_at"] - start) / 60, 2), "bikes": row["bikes"]}
            for row in rows
        ],
    }


def diagnose(path):
    meta, areas = load_external_study(path)
    days = meta["holdout_days"]
    if len(days) != 14 or days[0] != PERIOD["start"] or days[-1] != PERIOD["end"]:
        raise ValueError(f"Ожидался октябрьский архив за {PERIOD['start']}–{PERIOD['end']}.")
    if {area["id"] for area in areas} != set(REFERENCE):
        raise ValueError("В архиве отсутствует один из двух районов сравнения.")
    horizon_seconds = meta["horizon_min"] * 60
    timezone = ZoneInfo(meta["timezone"])
    all_classes = Counter(dict.fromkeys(DEFINITIONS, 0))
    area_rows = []
    examples = []
    followup_counts = []
    with closing(open_database(path)) as db:
        for area in areas:
            # The stock rule cannot select candidates above its fixed cutoff of one.
            frames = [
                {**frame, "candidates": [c for c in frame["candidates"] if c["bikes"] == 1]}
                for frame in area["frames"]
            ]
            decisions = [decision_at(frame, timezone) for frame in frames]
            ranked = rank_frames(frames, decisions, "stock", meta["horizon_min"])
            calls = queue_calls(ranked, DEFAULT_BUDGET, threshold=1)
            outcomes = Counter(call.outcome(MIN_LEAD_MIN * 60) for call in calls)
            reference = REFERENCE[area["id"]]
            if len(calls) != reference["issued"] or outcomes["none"] != reference["false"]:
                raise ValueError(f"Очередь не совпала с октябрьским отчётом для района {area['name']}.")
            counts = dict.fromkeys(DEFINITIONS, 0)
            station_names = {station["id"]: station["name"] for station in area["stations"]}
            for call in calls:
                if call.outcome(MIN_LEAD_MIN * 60) != "none":
                    continue
                rows = history(db, call, horizon_seconds)
                category = classify([row["bikes"] for row in rows])
                if counts[category] == 0:
                    examples.append(example_record(call, rows, category, area["id"], station_names, timezone))
                counts[category] += 1
                followup_counts.append(len(rows))
            area_rows.append({
                "id": area["id"], "name": area["name"], "total": outcomes["none"],
                "classes": counts, "issued": len(calls), "timely": outcomes["timely"],
                "late": outcomes["late"], "unknown": outcomes["unknown"],
            })
            all_classes.update(counts)
    total = sum(all_classes.values())
    return {
        "period": PERIOD,
        "total": total,
        "classes": dict(all_classes),
        "definitions": DEFINITIONS,
        "areas": area_rows,
        "examples": examples,
        "qa": {
            "issued": sum(area["issued"] for area in area_rows),
            "expected_false": sum(area["false"] for area in REFERENCE.values()),
            "median_observations_per_call": median(followup_counts) if followup_counts else None,
            "open_station_freshness_minutes": STALE_SECONDS // 60,
            "clock_skew_minutes": CLOCK_SKEW_SECONDS // 60,
            "horizon_minutes": meta["horizon_min"],
            "dispatch_cap": DEFAULT_BUDGET,
            "shift_hours": SHIFT_HOURS,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "ctbk.sqlite")
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "tuning-diagnostics.json")
    args = parser.parse_args()
    result = diagnose(args.db)
    write_text(args.output, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(f"Заявок без дефицита: {result['total']}. Диагностика: {args.output}")


if __name__ == "__main__":
    main()
